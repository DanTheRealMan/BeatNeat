"""Fingerprint look-alike actions use the selected language and the actual removal destination."""

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.removal_wording import duplicate_safety_text


@pytest.mark.parametrize(
    "language,files,recheck,bin_name,back",
    [
        ("de", "Dateien", "Erneut prüfen", "Windows-Papierkorb", "Zurück zu Werkzeuge"),
        ("fr", "Fichiers", "Recontrôler", "Corbeille Windows", "Retour"),
        ("es", "Archivos", "Volver a comprobar", "Papelera de reciclaje de Windows", "Volver"),
    ],
)
def test_look_alike_audit_retains_scope_and_destination(
    qtbot: QtBot, tmp_path: Path, language: str, files: str, recheck: str, bin_name: str, back: str
) -> None:
    engine = create_database(tmp_path / "draft.db")
    with using_catalog(load_catalog(language)):
        window = MainWindow(create_session_factory(engine))
        qtbot.addWidget(window)
        try:
            window.navigation.setCurrentRow(Workspace.TOOLS)
            window.tools_wiring.open_look_alikes()
            view = window.duplicates_workspace.look_alikes
            controller = window.look_alikes_controller
            assert view.back_button.text().startswith(back)
            assert view.duplicate_groups_model.horizontalHeaderItem(0).text() == files
            assert view.exact_duplicate_model.horizontalHeaderItem(1).text() == "SHA-256"
            assert view.verify_exact_duplicates_button.accessibleName() != (
                "Verify selected duplicate candidate bytes"
            )
            assert bin_name in duplicate_safety_text("windows_recycle_bin")
            assert bin_name not in duplicate_safety_text("managed_recovery")
            assert "BeatNeat" in duplicate_safety_text("windows_recycle_bin")
            controller._show_duplicate_groups(0, ())
            assert view.audit_button.text() == recheck
            assert "candidate groups" not in view.duplicate_status_label.text()
            assert "100" not in view.duplicate_status_label.text()
            controller._show_duplicate_groups(1500, ())
            assert "100" in view.duplicate_status_label.text()
            assert not view.auto_deduplicate_all_button.isEnabled()
            assert not view.apply_button.isEnabled()
            view.show_preview("Preview {path}")
            assert view.preview_text.toPlainText() == "Preview {path}"
            assert view.apply_button.isEnabled()
            view.show_preview("")
            assert not view.apply_button.isEnabled()
        finally:
            window.close()
            engine.dispose()


@pytest.mark.parametrize(
    "language,keep,move,bin_name",
    [
        ("de", "BEHALTEN", "VERSCHIEBEN", "Windows-Papierkorb"),
        ("fr", "CONSERVER", "DÉPLACER", "Corbeille Windows"),
        ("es", "CONSERVAR", "MOVER", "Papelera de reciclaje de Windows"),
    ],
)
def test_look_alike_preview_names_the_actual_destinations(
    language: str, keep: str, move: str, bin_name: str
) -> None:
    from beatneat.ui.look_alikes_controller import AutoDeduplicateGroupPlan, LookAlikesController

    paths = (Path("MOVE {n}.mp3"), Path("KEEP.mp3"))
    plan = AutoDeduplicateGroupPlan("a" * 64, Path("Original.mp3"), 98, paths, True)
    with using_catalog(load_catalog(language)):
        text = LookAlikesController._dedupe_preview_message(
            [plan], {paths[0]: "windows_recycle_bin", paths[1]: "managed_recovery"}
        )
    assert f"{keep} Original.mp3" in text
    assert f"{move} {paths[0]} → {bin_name}" in text
    assert f"{move} {paths[1]} → " in text
    assert "98" in text and "highest score tied" not in text
    assert text.count(bin_name) >= 1
    assert plan.remove_paths == paths


def test_look_alike_byte_results_distinguish_matches_from_candidates(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from beatneat.application.exact_duplicate_service import (
        ExactDuplicateAnalysis,
        ExactDuplicateGroup,
    )

    engine = create_database(tmp_path / "evidence.db")
    with using_catalog(load_catalog("de")):
        window = MainWindow(create_session_factory(engine))
        qtbot.addWidget(window)
        try:
            window.navigation.setCurrentRow(Workspace.TOOLS)
            window.tools_wiring.open_look_alikes()
            controller = window.look_alikes_controller
            monkeypatch.setattr(controller, "_selected_duplicate_group_digest", lambda: "a" * 64)
            controller._exact_duplicate_request_digest = "a" * 64
            result = ExactDuplicateAnalysis(
                "a" * 64, 3, 2, (), (tmp_path / "Sample.mp3",), (), False
            )
            controller._on_exact_duplicate_finished(result)
            assert "Keine bytegleichen Dateien" in controller.exact_duplicate_status.text()
            assert "1 veraltet" in controller.exact_duplicate_status.text()
            group = ExactDuplicateGroup("1" * 64, 1000, (tmp_path / "A.mp3", tmp_path / "B.mp3"))
            controller._on_exact_duplicate_finished(replace(result, exact_groups=(group,)))
            assert "1 bytegleiche Gruppe" in controller.exact_duplicate_status.text()
            assert controller.exact_duplicate_model.item(0, 3).text() == "\n".join(
                map(str, group.members)
            )
            assert not result.source_removal_authorized
            controller._on_exact_duplicate_finished(replace(result, cancelled=True))
            assert "abgebrochen" in controller.exact_duplicate_status.text()
        finally:
            window.close()
            engine.dispose()
