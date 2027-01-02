"""Time the Inbox page while it shows a second batch of songs."""

from time import perf_counter

import pytest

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
from tests.ui.test_inbox_page import Example

from beatneat.config import UserSettings
from beatneat.ui.inbox_choices import MenuContext
from beatneat.ui.inbox_page import InboxPage

pytestmark = pytest.mark.performance


def test_paged_worker_stays_responsive(qtbot):
    sample = Example()
    ctx = MenuContext(UserSettings())
    frames = []

    class TimedPage(InboxPage):
        def _show(self, phase, result):
            started = perf_counter()
            super()._show(phase, result)
            frames.append(perf_counter() - started)

    view = TimedPage(sample, ctx, lambda: sample)
    qtbot.addWidget(view)
    view.show()
    view.reload()
    qtbot.waitUntil(lambda: view.waiting.rowCount() == 100)
    assert len(sample.requests) == 2
    start = perf_counter()
    view.reload(100)
    assert perf_counter() - start < 0.25
    qtbot.waitUntil(
        lambda: view.waiting.rowCount() == 100 and view.waiting.item(0, 0).text() == "Song 100"
    )
    assert len(frames) == 2 and max(frames) < 0.25
    assert view.waiting.accessibleName()
