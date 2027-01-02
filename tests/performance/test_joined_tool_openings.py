"""Time first paint and event-loop gaps separately. Keep only this test's synthetic inventory."""

import gc
import os
import sys
from pathlib import Path
from time import perf_counter

import pytest
from PySide6.QtCore import QEvent, QObject
from tests.performance.test_inventory_ui_scale import seed_inventory
from tests.performance.test_v0911_proof_large_library import LONGEST, Beats, _turns, in_use

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.app import GUI_SWITCH_INTERVAL_SECONDS
from beatneat.ui.gui_thread_priority import (
    collections_in_the_event_loop,
    freeze_start_up_objects,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner

pytestmark = pytest.mark.performance

OPENINGS = (
    "lossless",
    "audio_leveling",
    "audio_trim",
    "research",
    "musicbrainz_recheck",
    "duplicates",
    "look_alikes",
    "folder_art",
    "release_ids",
    "credits",
    "comment_frames",
    "rolled_back_approvals",
    "plex_sidecars",
)


@pytest.fixture(scope="module")
def inventory(tmp_path_factory):
    """Set BEATNEAT_JOINED_PROOF to a dedicated test directory to reuse it across runs."""
    kept = os.environ.get("BEATNEAT_JOINED_PROOF")
    folder = Path(kept) if kept else tmp_path_factory.mktemp("joined")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "synthetic-joined-300000.sqlite3"
    marker = folder / "synthetic-joined-300000.ready"
    if not marker.is_file():
        assert not path.exists(), "Use an empty directory for the synthetic inventory"
        started = perf_counter()
        engine = create_database(path)
        try:
            seed_inventory(engine)
        finally:
            engine.dispose()
        marker.touch()
        print(f"Built inventory in {perf_counter() - started:.2f}s", flush=True)
    assert path.is_file()
    return path


class FirstPaint(QObject):
    painted = None

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Paint and self.painted is None:
            self.painted = perf_counter()
        return False


def _settle(window):
    """Keep dispatching through delivery of the counts, including queued follow-up reads."""
    deadline = perf_counter() + 45
    _turns(500)
    while any(runner.busy for runner in window.findChildren(TaskRunner)):
        assert perf_counter() < deadline, "The opening reads did not finish"
        _turns(100)
    _turns(250)


@pytest.fixture(scope="module")
def window(inventory, qapp):
    before = sys.getswitchinterval()
    sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)
    engine = create_database(inventory)
    try:
        with collections_in_the_event_loop(qapp):
            made = MainWindow(
                create_session_factory(engine),
                user_settings=UserSettings(),
                defer_startup_work=True,
            )
            made.resize(1280, 860)
            made.navigation.setCurrentRow(Workspace.TOOLS)
            made.show()
            # As the program does: no later clean-up walks what the start made.
            freeze_start_up_objects()
            try:
                _turns(1_000)
                _settle(made)
                assert made.inventory_model.total_rows == 300_000
                yield made
            finally:
                made.close()
                made.deleteLater()
                _turns(200)
                gc.unfreeze()
    finally:
        engine.dispose()
        sys.setswitchinterval(before)


# Without the coverage recorder: nobody's window runs with it, and it takes a good part of the time.
@pytest.mark.no_cover
@pytest.mark.parametrize("key", OPENINGS)
def test_first_openings_with_three_hundred_thousand_songs(window, key):
    wiring = window.tools_wiring
    if key == "look_alikes" and window.navigation.currentRow() != Workspace.DUPLICATES:
        # Returning from Duplicates used to count the entire Tools directory on the click.
        wiring.open_duplicate_copies_tool()
        _settle(window)
    paint = FirstPaint()
    with in_use(window), Beats() as beats:
        start = perf_counter()
        if key == "duplicates":
            wiring.open_duplicate_copies_tool()
            page = window.duplicates_workspace
        else:
            wiring.open_tool(key)
            page = (
                window.tools_workspace.current_moved_page()
                or window.tools_workspace.pages.currentWidget()
            )
            assert page is not window.tools_workspace.list_page
        # On both Research pages the scroll area covers its parent completely. Qt can
        # skip painting that parent, but always paints the visible tab bar inside it.
        target = page.parts if key in {"research", "musicbrainz_recheck"} else page
        if key == "plex_sidecars":
            # The scroll area also covers this shell. Its title paints on every opening.
            target = page.header.title_label
        target.installEventFilter(paint)
        _settle(window)
        target.removeEventFilter(paint)
    assert paint.painted is not None and page.isVisible()
    shown = paint.painted - start
    print(f"{key} shown={shown:.4f}s longest={beats.longest:.4f}s", flush=True)
    assert beats.longest <= LONGEST, (key, shown, beats.longest)
    if key in {
        "release_ids",
        "credits",
        "comment_frames",
        "rolled_back_approvals",
        "plex_sidecars",
    }:
        assert shown <= LONGEST
