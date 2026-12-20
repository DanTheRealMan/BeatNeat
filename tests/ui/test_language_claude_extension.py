"""The Claude playback extension uses the draft language only in the settings UI."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFileDialog, QFormLayout, QWidget

from beatneat.automation import claude_extension
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.claude_extension_settings import ClaudeExtensionRow


@pytest.mark.parametrize(
    ("language", "verb", "failed"),
    [
        ("de", "speichern", "Nicht gespeichert"),
        ("fr", "Enregistrer", "Échec"),
        ("es", "Guardar", "No se ha guardado"),
    ],
)
def test_playback_extension_in_drafts(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    verb: str,
    failed: str,
) -> None:
    target = tmp_path / "Música {name}.mcpb"
    answers = iter(["", str(target.with_suffix(".zip")), str(target)])
    offers = []

    def choose(_parent: QWidget, title: str, name: str, kinds: str) -> tuple[str, str]:
        offers.append((title, name, kinds))
        return next(answers, str(target)), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    with using_catalog(load_catalog(language)):
        page = QWidget()
        qtbot.addWidget(page)
        form = QFormLayout(page)
        row = ClaudeExtensionRow()
        row.add_rows(form)
        label = form.labelForField(row.actions)
        assert label.text() == row.status.accessibleName() != "Play from the Claude app"
        assert verb in row.save_button.text()
        assert (
            "BeatNeat.mcpb" in row.save_button.toolTip()
            and "Save " not in row.save_button.toolTip()
        )
        initial = row.status.text()
        assert "Claude" in initial and "Adds BeatNeat" not in initial
        row.save_button.click()
        assert row.status.text() == initial
        title, name, kinds = offers[0]
        assert verb in title and name == "BeatNeat.mcpb"
        assert "(*.mcpb)" in kinds and kinds != "Claude extension (*.mcpb)"
        row.save_button.click()
        assert failed in row.status.text() and ".mcpb" in row.status.text()
        assert "Choose a file" not in row.status.text() and not target.exists()
        row.save_button.click()
        assert target.name in row.status.text() and "Double-click" not in row.status.text()
        assert target.read_bytes() == claude_extension.package()

        def fail(_path: Path) -> Path:
            raise OSError("BeatNeat couldn't save the file: test {detail}.") from OSError(
                "test {detail}"
            )

        monkeypatch.setattr(claude_extension, "save", fail)
        row.save_button.click()
        assert failed in row.status.text() and "test {detail}" in row.status.text()
        assert "couldn't save" not in row.status.text()
