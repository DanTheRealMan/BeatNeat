"""Keep starts checked for edited values and can be changed on a single song."""

from PySide6.QtCore import Qt
from tests.ui.test_v0865_review_saved_covers import _select, _window
from tests.unit.application.test_v0910_own_words import _write
from tests.unit.application.test_v0910_own_words import library as library


def test_own_title_and_date_in_review(library, tmp_path, qtbot):
    service, path, _ = _write(library)
    window = _window(qtbot, service.session_factory, tmp_path)
    window.show()
    model = window.review_page.review_model
    row = next(
        i
        for i in range(model.rowCount())
        if window.review_queue_controller.review_item_at_row(i).path == str(path)
    )
    _select(window, (row,))
    title = window.review_page.lock_title_field_checkbox
    date = window.review_page.lock_date_field_checkbox
    assert title.isChecked() and date.isChecked()
    assert "You changed this on" in title.toolTip()
    assert title.isEnabled()
    qtbot.keyClick(title, Qt.Key.Key_Space)
    assert not title.isChecked() and date.isChecked()


def test_click_compare_then_make_only_missing(library, tmp_path, qtbot, monkeypatch):
    from dataclasses import replace

    from tests.ui.test_t1090_duplicates import Comparison
    from tests.unit.automation.test_v08xp2_genre_repair import _copy

    from beatneat.ui.navigation_map import Workspace

    seeded, service = library
    path = _copy(service, seeded, "No print", "Rock")
    window = _window(qtbot, service.session_factory, tmp_path)
    window.resize(1400, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    page = window.duplicates_workspace
    controller = window.duplicates_controller
    qtbot.waitUntil(lambda: not controller.busy(), timeout=12000)
    comparison = Comparison(0)
    controller._hooks = replace(
        controller._hooks, service_factory=lambda: comparison, persistent_compare=False
    )
    qtbot.mouseClick(page.compare_again_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: page.print_button.isVisible() and not controller.busy(), timeout=12000)
    assert "1 song" in page.print_note.text()
    asked = []
    monkeypatch.setattr(
        window.fingerprint_controller,
        "start_fingerprinting_paths",
        lambda paths, automatic: asked.append((paths, automatic)),
    )
    qtbot.mouseClick(page.print_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(asked))
    assert asked == [((path,), False)]
