"""The upgrade guide shows a real command preview without reading an AI app's settings."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from beatneat.installer.ai_apps import AiApps
from beatneat.ui.earlier_commands import EarlierCommands


def test_guide_previews_only_sample_commands(qapp: QApplication, tmp_path: Path) -> None:
    from scripts.guide_earlier_commands import capture

    saved: list[str] = []
    existing = set(qapp.topLevelWidgets())

    def inspect(widget: QWidget, name: str) -> None:
        assert isinstance(widget, EarlierCommands)
        assert widget.isVisible() and widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        choice = widget.findChild(QComboBox)
        assert choice is not None and choice.currentText() == "Claude app"
        assert widget.change.isVisible() and widget.change.isEnabled()
        assert widget.notice.text().startswith("Change mp3-cleaner.exe to beatneat.exe.")
        assert widget.notice.height() >= widget.notice.heightForWidth(widget.notice.width())
        assert str(tmp_path) not in widget.notice.text()
        saved.append(name)

    with patch.object(AiApps, "__init__", side_effect=AssertionError("No app discovery")):
        capture(tmp_path, inspect)

    assert saved == ["earlier-commands"]
    assert not list(tmp_path.iterdir())
    added = set(qapp.topLevelWidgets()) - existing
    assert not any(isinstance(window, EarlierCommands) for window in added)


def test_upgrade_guide_shows_the_proposed_change_in_both_themes() -> None:
    guide = (Path(__file__).parents[2] / "docs/beatneat-upgrade.md").read_text(encoding="utf-8")
    section = guide.split("## Commands and AI apps", 1)[1].split("\n## ", 1)[0]
    assert 'srcset="images/earlier-commands-midnight.png"' in section
    assert 'src="images/earlier-commands-daylight.png"' in section
    assert 'alt="Claude app' in section
    assert "mp3-cleaner.exe" in section and "beatneat.exe" in section


def test_desktop_checks_on_worker_and_review_opens_only_after_a_click(
    qtbot, tmp_path: Path
) -> None:
    from threading import current_thread, main_thread
    from unittest.mock import Mock

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from beatneat import platform_paths
    from beatneat.installer import system
    from beatneat.ui.install_offers import InstallOffers

    window = QWidget()
    window._safe_mode = False
    qtbot.addWidget(window)
    window.show()
    offers = InstallOffers(window, tmp_path)
    observed = []

    def look():
        observed.append(current_thread() is not main_thread())
        return {}, {"claude_app": None, "codex": None}

    apps = Mock()
    apps.look_for_review.side_effect = look
    execute = QMessageBox.exec

    def choose(box):
        assert current_thread() is main_thread()
        assert box.text() == "Two AI apps still start the old command."
        assert box.defaultButton().text() == "Later"
        assert box.escapeButton().text() == "Later"
        button = next(b for b in box.buttons() if b.text().startswith("Review earlier commands"))
        assert window.findChild(EarlierCommands) is None
        QTimer.singleShot(0, button, button.click)
        QTimer.singleShot(3000, box, box.reject)
        return execute(box)

    with (
        patch.object(platform_paths, "has_admitted_paths", return_value=True),
        patch.object(platform_paths, "platform_data_dir", return_value=tmp_path),
        patch.object(system, "apps_on_this_computer", return_value=apps),
        patch.object(QMessageBox, "exec", choose),
    ):
        offers.check_earlier_commands()
        qtbot.waitUntil(lambda: window.findChild(EarlierCommands) is not None)
        review = window.findChild(EarlierCommands)
        assert review.isVisible() and review.findChild(QComboBox).count() == 2
        assert not review.change.isEnabled()
        review.reject()
        offers.check_earlier_commands()
        assert not offers.busy
    assert observed == [True]
    apps.renew_command.assert_not_called()
