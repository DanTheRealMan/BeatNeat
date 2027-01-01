"""Desktop log limits and the private preview use synthetic logs only."""

import logging
from logging.handlers import RotatingFileHandler

import pytest
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QSpinBox

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.logging import configure_logging
from beatneat.ui.main_window import MainWindow


@pytest.mark.parametrize("language", ["de", "es", "fr"])
def test_size_help_explains_both_ranges_in_the_display_language(language):
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_pages as words
    from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
    from beatneat.ui.setting_details.render import details_plain

    reference = SETTINGS_BY_FIELD["diagnostics_file_kib"]
    with using_catalog(load_catalog(language)):
        text = details_plain(reference, reference.details)
        assert words.LOG_SMALL_EFFECT() in text
        assert words.LOG_LARGE_EFFECT() in text
    assert len(reference.details.options) == 2
    for option in reference.details.options:
        assert option.effect not in text
    assert "256" in text and "8192" in text


def test_limit_is_bounded_and_profiles_keep_it():
    assert UserSettings().diagnostics_file_kib == 1024
    for bad in (0, 255, 8193, True, 1.2):
        with pytest.raises(ValueError):
            UserSettings(diagnostics_file_kib=bad)
    service = SettingsProfileService()
    chosen = UserSettings(diagnostics_file_kib=8192)
    doc = service.portable_document(chosen)
    assert service.preview_document(doc, UserSettings()).settings == chosen


def test_automation_preview_excludes_values_and_never_returns_raw_lines(tmp_path):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        service.invoke("settings.update", {"changes": {"diagnostics_file_kib": 256}})
        assert service.invoke("settings.get")["diagnostics_file_kib"] == 256
        (service.paths.log_dir / "beatneat.jsonl").write_bytes(
            b'{"timestamp":"2026-02-11T01:02:03Z","event":"private title",'
            b'"path":"/private/path","setting":"private value","key":"private key"}\n'
            b"private malformed line\n"
        )
        result = service.invoke("settings.log_preview")
        assert result["incomplete"] and len(result["lines"]) == 1
        assert "private" not in str(result)
    finally:
        service.close()


def test_save_sets_rotation_and_preview_is_read_only(tmp_path, qtbot):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    log = service.paths.log_dir / "beatneat.jsonl"
    log.write_bytes(b'{"timestamp":"2026-02-11T01:02:03Z","event":"secret-name"}\n')
    window = MainWindow(service.session_factory, diagnostics_log_path=log)
    qtbot.addWidget(window)
    try:
        size = window.findChild(QSpinBox, "diagnosticsFileKiB")
        assert size and (size.minimum(), size.value(), size.maximum()) == (256, 1024, 8192)
        size.setValue(512)
        window.save_settings()
        assert any(
            isinstance(h, RotatingFileHandler) and h.maxBytes == 512 * 1024 and h.backupCount == 3
            for h in logging.getLogger("beatneat").handlers
        )
        window.findChild(QPushButton, "diagnosticsPreview").click()
        preview = window.findChild(QPlainTextEdit, "diagnosticsPreviewText")
        qtbot.waitUntil(lambda: "Other diagnostic event" in preview.toPlainText())
        assert preview.isReadOnly() and "secret-name" not in preview.toPlainText()
    finally:
        configure_logging()
        window.close()
        service.close()
