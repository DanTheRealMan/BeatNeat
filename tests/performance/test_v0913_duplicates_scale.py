"""Measure synchronous desktop work with a full page and a 300,000-song library."""

from dataclasses import replace
from pathlib import Path
from time import perf_counter

import pytest
from PySide6.QtWidgets import QApplication
from sqlalchemy import text
from tests.performance.test_inventory_ui_scale import seed_inventory

# Preserve the desktop fixtures when the performance process collects this module.
from tests.ui.conftest import (
    delete_windows_closed_by_earlier_tests as delete_windows_closed_by_earlier_tests,
)
from tests.ui.conftest import end_with_no_thread_running as end_with_no_thread_running
from tests.ui.conftest import genre_reads_open as genre_reads_open
from tests.ui.conftest import no_plex_watermark_reads as no_plex_watermark_reads
from tests.ui.conftest import qapp as qapp
from tests.ui.conftest import (
    release_keyboard_modifiers_after_each_test as release_keyboard_modifiers_after_each_test,
)
from tests.ui.conftest import (
    release_mouse_buttons_after_each_test as release_mouse_buttons_after_each_test,
)
from tests.ui.conftest import (
    restore_the_application_style_sheet as restore_the_application_style_sheet,
)
from tests.ui.test_v08xl_duplicates_refresh import window as window
from tests.ui.test_v0864_duplicates_panes import SavedComparison, _two_copies

from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import StructuredWriteDialog

pytestmark = pytest.mark.performance


def test_tick_group_and_question_stay_responsive(window, qtbot):
    with window._session_factory() as session:
        engine = session.get_bind()
    seed_inventory(engine)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM inventory_records")) == 300_000
    service = SavedComparison([_two_copies(i, f"Sample {i}") for i in range(250)])
    controller = window.duplicates_controller
    controller._hooks = replace(
        controller._hooks,
        service_factory=lambda: service,
        persistent_compare=True,
        write_refusal=lambda *_a, **_k: None,
    )
    window.show()
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    page = window.duplicates_workspace
    compare = page.comparison
    qtbot.waitUntil(lambda: len(compare.cards) == 2 and not controller.busy(), timeout=10000)
    qtbot.waitUntil(lambda: bool(controller._plans) and not controller.busy(), timeout=10000)
    QApplication.processEvents()

    start = perf_counter()
    compare.copy_table.cellWidget(1, 1).click()
    QApplication.processEvents()
    tick = perf_counter() - start
    assert not compare.copy_table.cellWidget(1, 1).isChecked()
    start = perf_counter()
    page.group_list.selectRow(1)
    QApplication.processEvents()
    group = perf_counter() - start
    assert page.selected_group_id() == service.groups[1]["group_id"]

    # Worker latency is outside this interval. Time presentation from a finished preview.
    preview = service.preview_duplicate_copies_removal(
        paths=[Path(m["path"]) for m in service.groups[1]["members"]]
    )
    start = perf_counter()
    spec = removal_confirmation(preview, show_kept=True)
    dialog = StructuredWriteDialog(spec, window)
    dialog.show()
    QApplication.processEvents()
    question = perf_counter() - start
    assert dialog.isVisible()
    dialog.reject()
    qtbot.waitUntil(lambda: not controller.busy())
    print(f"300000 songs: tick {tick:.4f}s, group {group:.4f}s, question {question:.4f}s")
    assert max(tick, group, question) < 0.25
