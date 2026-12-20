"""0.7.74: the desktop window opens at once and stays responsive with a large library.

With a production library (a 20,374-row Review queue, 438k file events, a 31k-file recovery
folder on a NAS) the window took ~10 minutes to appear and a settings save froze it for ~4. The
heavy reads now run on background threads (``defer_startup_work``, the desktop application),
their results are applied on the GUI thread, a stale result is ignored, and a settings save
re-reads or re-styles only what the changed settings affect. Everything here is synthetic; the
reads are fakes that record the thread they ran on.
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QProgressBar, QWidget

import beatneat.ui.main_window as main_window_module
import beatneat.ui.review_records as review_records_module
from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.application.recovery_attention import (
    RecoveryAttention,
    RecoveryAttentionReport,
    RecoveryAttentionService,
)
from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewQueueItem
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import backup_controls
from beatneat.ui.artwork_lookup_controller import ArtworkLookupController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_selection_controller import ReviewSelectionController

# 0.7.95: 30 s for a background read to land (10 s ran out once in a loaded full matrix,
# where a discarded read is followed by a second walk).
_WAIT_MS = 30_000


def _item(tmp_path: Path, index: int, *, title: str = "Track") -> ReviewQueueItem:
    return ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(tmp_path / f"track-{index:04d}.mp3"),
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"{title} {index}",
        proposed_artist="Synthetic artist",
        proposed_album="Synthetic album",
        confidence_score=0.9,
        candidate_count=1,
        review_state="required",
        provider="Synthetic",
        reason="Synthetic evidence",
    )


class _QueueReads:
    """``list_full_queue`` replaced: returns ``items``, records threads, can be held."""

    def __init__(self, items: list[ReviewQueueItem]) -> None:
        self.items = items
        self.threads: list[threading.Thread] = []
        self.release = threading.Event()
        self.release.set()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _QueueReads:
        reads = self

        def list_full_queue(_repository: object, **_filters: object) -> list[ReviewQueueItem]:
            reads.threads.append(threading.current_thread())
            items = list(reads.items)
            reads.release.wait(10)
            return items

        monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", list_full_queue)
        monkeypatch.setattr(
            IdentificationReviewRepository,
            "list_current_candidates",
            lambda _self, _path, *, limit: (),
            raising=False,
        )
        return self


@pytest.fixture(autouse=True)
def _fresh_recovery_cache() -> object:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def _window(
    qtbot: object, tmp_path: Path, *, defer: bool = True, **settings: object
) -> tuple[MainWindow, object]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    # 0.8.58: every state, so the count line reads "N proposals" (To decide is a filter).
    settings.setdefault("review_start_state", "all")
    window = MainWindow(
        factory,
        user_settings=UserSettings(**settings),  # type: ignore[arg-type]
        defer_startup_work=defer,
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window, factory


# --- the Review queue ------------------------------------------------------------------------


def test_the_review_queue_arrives_from_a_background_read(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(25)]).install(monkeypatch)
    reads.release.clear()

    window, _factory = _window(qtbot, tmp_path)

    # The window exists before the queue does; the queue is read on another thread.
    assert window.review_page.review_model.rowCount() == 0
    assert window.review_page.review_filter_count.text() == "Loading proposals…"
    reads.release.set()
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 25, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert reads.threads and all(thread is not threading.main_thread() for thread in reads.threads)
    assert window.review_page.review_filter_count.text() == "25 proposals"


def test_an_actions_refresh_supersedes_a_background_read(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index, title="Stale") for index in range(3)])
    reads.install(monkeypatch)
    reads.release.clear()
    window, _factory = _window(qtbot, tmp_path)
    # 0.7.78: the startup's background read starts on the first event-loop turn after the
    # window is built. Without this wait the reload below ran first, the read started only
    # in pytest-qt's teardown event processing and could deliver after monkeypatch had
    # restored the real repository ("Unknown inventory path" at teardown, 1 run in 3-6).
    # The start's read is held here.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            len(reads.threads) == 1 and window.review_queue_controller._review_queue_runner.busy
        ),
        timeout=_WAIT_MS,
    )

    # An action's own refresh while the start's read is still held (0.7.80: read in the
    # background too): the held read predates the action's change, so its rows never show.
    fresh = [_item(tmp_path, index, title="Fresh") for index in range(2)]
    monkeypatch.setattr(
        IdentificationReviewRepository,
        "list_full_queue",
        lambda _repository, **_filters: list(fresh),
    )
    window.review_queue_controller.reload_review_queue()
    assert window.review_page.review_model.rowCount() == 0
    reads.release.set()
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 2, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    # The runner reports idle only after it delivered the action's read (the held one was
    # ignored). 0.7.78: the action's read was pending while the held read ran and started from
    # its completion slot, so "idle" is only final once nothing is pending.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            not window.review_queue_controller._review_queue_runner.busy
            and not window.review_queue_controller._review_queue_reload_pending
        ),
        timeout=_WAIT_MS,
    )

    assert window.review_page.review_model.rowCount() == 2
    assert {item.proposed_title for item in window._review_items} == {"Fresh 0", "Fresh 1"}
    # The held read was the only one of the stale rows (the action's read used the fresh rows'
    # replacement): nothing is left to deliver after the test.
    assert len(reads.threads) == 1


def test_a_reload_before_the_start_load_begins_makes_it_unnecessary(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path)

    # Before the first event-loop turn after the build:
    window.review_queue_controller.reload_review_queue()
    # 0.7.80: an action's refresh is read in the background too, and counts as a generation.
    assert window.review_queue_controller._review_queue_generation == 1
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 4, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.waitUntil(
        lambda: not window.review_queue_controller._review_queue_runner.busy, timeout=_WAIT_MS
    )  # type: ignore[attr-defined]
    qtbot.wait(100)  # type: ignore[attr-defined]

    # Only that read ran (off the GUI thread); the start's background read was not started.
    assert len(reads.threads) == 1
    assert reads.threads[0] is not threading.main_thread()
    assert not window.review_queue_controller._review_queue_runner.busy
    assert window.review_page.review_filter_count.text() == "4 proposals"


def test_filtering_review_does_not_read_the_database(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [
        _item(tmp_path, index, title="Zebrafinch" if index in {2, 5, 7} else "Track")
        for index in range(12)
    ]
    reads = _QueueReads(items).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path, defer=False)
    assert window.review_page.review_model.rowCount() == 12
    before = len(reads.threads)

    # A word no temporary path contains (the search also matches each row's path).
    window.review_page.review_search_box.setText("zebrafinch")

    assert len(reads.threads) == before
    assert window.review_page.review_model.rowCount() == 3


# --- a settings save -------------------------------------------------------------------------


def test_saving_an_unrelated_setting_neither_restyles_nor_rereads(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(5)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path, defer=False)
    styles: list[str] = []
    monkeypatch.setattr(QApplication, "setStyleSheet", lambda _app, sheet: styles.append(sheet))
    redraws: list[int] = []
    real_show = window.review_queue_controller.show_review_queue
    monkeypatch.setattr(
        window.review_queue_controller,
        "show_review_queue",
        lambda items, **options: redraws.append(len(items)) or real_show(items, **options),
    )
    before = len(reads.threads)

    window.findChild(QLineEdit, "githubCredentialRefEdit").setText("keyring:github/mp3-cleaner")
    window.save_settings()

    assert window.settings_save_status.text() == "Saved just now"
    assert len(reads.threads) == before
    assert styles == []
    assert redraws == []


def test_saving_a_queue_setting_rereads_and_a_view_setting_redraws(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(5)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path, defer=False)
    redraws: list[int] = []
    real_show = window.review_queue_controller.show_review_queue
    monkeypatch.setattr(
        window.review_queue_controller,
        "show_review_queue",
        lambda items, **options: redraws.append(len(items)) or real_show(items, **options),
    )
    before = len(reads.threads)

    # How a loaded row is drawn (its path change): redrawn, not read again.
    include_disc = window.settings_controls.include_disc_when_single_setting
    include_disc.setChecked(not include_disc.isChecked())
    window.save_settings()
    assert len(reads.threads) == before
    assert redraws == [5]

    # What a row is made from (the featured-artist policy): read again.
    policy = window.findChild(QComboBox, "featuredArtistPolicyComboBox") or (
        window.settings_controls.featured_artist_policy_setting
    )
    policy.setCurrentIndex((policy.currentIndex() + 1) % policy.count())
    window.save_settings()
    assert len(reads.threads) == before + 1


def test_saving_a_theme_restyles_once(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path, defer=False, theme="midnight")
    styles: list[str] = []
    monkeypatch.setattr(QApplication, "setStyleSheet", lambda _app, sheet: styles.append(sheet))

    window.settings_controls.theme_setting.setCurrentIndex(
        window.settings_controls.theme_setting.findData("light")
    )
    window.save_settings()

    assert len(styles) == 1


def test_a_deferred_window_reloads_review_in_the_background_after_a_queue_setting(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 4, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.waitUntil(
        lambda: not window.review_queue_controller._review_queue_runner.busy, timeout=_WAIT_MS
    )  # type: ignore[attr-defined]
    reads.items = [_item(tmp_path, index) for index in range(6)]
    reads.release.clear()

    policy = window.settings_workspace.open_field("featured_artist_policy")
    assert isinstance(policy, QComboBox)
    policy.setCurrentIndex((policy.currentIndex() + 1) % policy.count())
    window.save_settings()

    assert window.settings_save_status.text() == "Saved just now"  # the save did not wait
    assert window.review_page.review_model.rowCount() == 4
    reads.release.set()
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 6, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert reads.threads[-1] is not threading.main_thread()


# --- the restart-safe Undo history ------------------------------------------------------------


def test_restart_safe_undo_is_restored_in_the_background_never_over_a_newer_receipt(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    held = threading.Event()
    threads: list[threading.Thread] = []
    restored = main_window_module._RestartSafeUndo(
        artwork_receipt=SimpleNamespace(source_path=tmp_path / "cover.mp3"),  # type: ignore[arg-type]
        artwork_error=None,
        file_receipt=SimpleNamespace(name="restored file receipt"),  # type: ignore[arg-type]
        file_error=None,
        bulk_receipt=SimpleNamespace(name="restored bulk receipt"),  # type: ignore[arg-type]
        bulk_error=None,
    )

    def load(_factory: object) -> object:
        threads.append(threading.current_thread())
        held.wait(10)
        return restored

    monkeypatch.setattr(main_window_module, "_load_restart_safe_undo", load)
    monkeypatch.setattr(ReviewSelectionController, "update_file_write_actions", lambda self: None)
    monkeypatch.setattr(ArtworkLookupController, "update_artwork_write_actions", lambda self: None)
    window, _factory = _window(qtbot, tmp_path)

    # Until it arrives no Undo is offered (fail closed).
    assert window._last_file_receipt is None and window._last_artwork_receipt is None
    # The restore starts once the window is built (the next event-loop turn) and is held.
    qtbot.waitUntil(lambda: bool(threads), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    newer = SimpleNamespace(source_path=tmp_path / "newer.mp3")
    window._last_artwork_receipt = newer  # a cover write completed meanwhile
    window._last_bulk_file_receipt = SimpleNamespace(name="a batch written meanwhile")
    window._last_bulk_file_receipt = None  # ... and undone meanwhile
    held.set()
    qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)  # type: ignore[attr-defined]

    assert threads and threads[0] is not threading.main_thread()
    assert window._last_artwork_receipt is newer  # the newer receipt is kept
    assert window._last_file_receipt is restored.file_receipt
    # Set and cleared again meanwhile: still newer than the restore, so it is not replaced.
    assert window._last_bulk_file_receipt is None


def test_a_failed_restore_offers_no_undo(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)

    def fail(_factory: object) -> object:
        raise OSError("share unavailable")

    monkeypatch.setattr(main_window_module, "_load_restart_safe_undo", fail)
    window, _factory = _window(qtbot, tmp_path)
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "unavailable" in window.review_page.review_action_status.text(), timeout=_WAIT_MS
    )
    assert window._last_file_receipt is None
    assert window._last_artwork_receipt is None
    assert window._last_bulk_file_receipt is None


# --- Settings > Safety > Current backup usage -------------------------------------------------


def _backup_folder(tmp_path: Path) -> Path:
    root = tmp_path / "backups"
    (root / ("a" * 32)).mkdir(parents=True)
    (root / ("a" * 32) / "one.mp3").write_bytes(b"1234")
    (root / ("a" * 32) / "two.mp3").write_bytes(b"56")
    return root


def test_backup_usage_is_measured_off_the_gui_thread_and_judged_again_without_a_walk(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    walks: list[threading.Thread] = []
    real_measure = backup_controls.measure_recovery_usage

    def measure(path: Path, **options: object) -> object:
        walks.append(threading.current_thread())
        return real_measure(path, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(backup_controls, "measure_recovery_usage", measure)
    window, factory = _window(qtbot, tmp_path, defer=False, backup_directory=str(root))
    status = window.settings_controls.backup_usage_status

    qtbot.waitUntil(lambda: status.text().startswith("2 files ·"), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert walks and all(thread is not threading.main_thread() for thread in walks)
    walked = len(walks)

    # A limit change judges the same measurement again: no walk.
    window.settings_controls.recovery_min_free_percent_setting.setValue(
        window.settings_controls.recovery_min_free_percent_setting.value() + 1
    )
    assert len(walks) == walked
    assert status.text().startswith("2 files ·")

    # A journaled write (any process) makes it stale: the next refresh walks again.
    WorkflowActivityEventStore(factory).append(  # type: ignore[arg-type]
        operation_kind="backup_clear",
        event_type="STARTED",
        source_path=root,
        message="Synthetic write.",
        operation_id="b" * 32,
    )
    (root / ("a" * 32) / "three.mp3").write_bytes(b"7")
    window.backup_controls.refresh_backup_usage()
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert len(walks) == walked + 1


def _journaled_write(factory: object, root: Path, name: str, operation: str) -> None:
    """A write that any process journals, and the file it put in the recovery folder."""

    WorkflowActivityEventStore(factory).append(  # type: ignore[arg-type]
        operation_kind="backup_clear",
        event_type="STARTED",
        source_path=root,
        message="Synthetic write.",
        operation_id=operation * 32,
    )
    (root / ("a" * 32) / name).write_bytes(b"7")


def _measured_window(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, measure: object
) -> tuple[MainWindow, object, Path]:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    monkeypatch.setattr(backup_controls, "measure_recovery_usage", measure)
    window, factory = _window(qtbot, tmp_path, defer=False, backup_directory=str(root))
    status = window.settings_controls.backup_usage_status
    controls = window.backup_controls
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            status.text().startswith("2 files ·")
            and not controls._backup_usage_runner.busy
            and not controls._backup_mark_runner.busy
        ),
        timeout=_WAIT_MS,
    )
    return window, factory, root


def test_a_refresh_while_the_journals_are_read_reads_them_again(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.61: a refresh that came while the journals were being read (a limit change had
    asked) was answered by that read, which had read them before the write the refresh
    followed: "2 files" stayed after a third was added (Linux CI). They are read again."""

    walks: list[Path] = []
    real_measure = backup_controls.measure_recovery_usage

    def measure(path: Path, **options: object) -> object:
        walks.append(path)
        return real_measure(path, **options)  # type: ignore[arg-type]

    window, factory, root = _measured_window(qtbot, tmp_path, monkeypatch, measure)
    status = window.settings_controls.backup_usage_status
    walked = len(walks)
    real_mark = backup_controls.recovery_journal_mark
    hold = {"next": True}
    read, release = threading.Event(), threading.Event()

    def mark(session_factory: object) -> tuple[int, ...]:
        value = real_mark(session_factory)  # type: ignore[arg-type]
        if hold.pop("next", False):
            read.set()
            release.wait(_WAIT_MS / 1000)
        return value

    monkeypatch.setattr(backup_controls, "recovery_journal_mark", mark)
    limit = window.settings_controls.recovery_min_free_percent_setting
    limit.setValue(limit.value() + 1)
    # Its read has read the journals and has not ended when the write and the refresh come.
    assert read.wait(_WAIT_MS / 1000)
    _journaled_write(factory, root, "three.mp3", "b")
    window.backup_controls.refresh_backup_usage()
    release.set()
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert len(walks) == walked + 1


def test_a_refresh_after_a_walk_read_its_closing_mark_is_checked_again(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.61: a walk reads the journals when it ends. A write and a refresh after that read,
    before its result arrived, were answered by that result (current by its own mark): the
    figures missed the write. The result is now checked against the journals once more."""

    walks: list[Path] = []
    real_measure = backup_controls.measure_recovery_usage
    state = {"hold_closing": False, "closing_next": False}
    read, release = threading.Event(), threading.Event()

    def measure(path: Path, **options: object) -> object:
        walks.append(path)
        result = real_measure(path, **options)  # type: ignore[arg-type]
        if state["hold_closing"]:
            state["hold_closing"], state["closing_next"] = False, True
        return result

    window, factory, root = _measured_window(qtbot, tmp_path, monkeypatch, measure)
    status = window.settings_controls.backup_usage_status
    controls = window.backup_controls
    walked = len(walks)
    real_mark = backup_controls.recovery_journal_mark

    def mark(session_factory: object) -> tuple[int, ...]:
        value = real_mark(session_factory)  # type: ignore[arg-type]
        if state["closing_next"]:
            state["closing_next"] = False
            read.set()
            release.wait(_WAIT_MS / 1000)
        return value

    monkeypatch.setattr(backup_controls, "recovery_journal_mark", mark)
    # A write starts a walk; it is held once it has read its closing mark.
    state["hold_closing"] = True
    _journaled_write(factory, root, "three.mp3", "b")
    controls.refresh_backup_usage()
    qtbot.waitUntil(read.is_set, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    # Another write, and a refresh that finds the walk still running.
    _journaled_write(factory, root, "four.mp3", "c")
    controls.refresh_backup_usage()
    qtbot.waitUntil(lambda: not controls._backup_mark_runner.busy, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert controls._backup_usage_runner.busy and status.text().startswith("2 files ·")
    release.set()
    qtbot.waitUntil(lambda: status.text().startswith("4 files ·"), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert len(walks) == walked + 2


def test_early_capacity_refuses_only_from_a_current_measurement(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(
        qtbot,
        tmp_path,
        defer=False,
        backup_directory=str(root),
        recovery_limit_mode="file_count",
        recovery_max_file_count=3,
    )
    window.backup_controls._backup_usage_runner.discard()
    window.backup_controls._backup_usage_measurement = None
    monkeypatch.setattr(backup_controls, "recovery_disk_space", lambda _root: (100, 4))

    # No current measurement: the limits are left to the removal's own check (which walks
    # the folder in its worker); the low-disk confirmation is still asked.
    early = window.backup_controls._early_recovery_capacity(
        root, planned_file_count=5, planned_bytes=1
    )
    assert early.allowed
    assert early.low_disk_warning
    assert "checked before anything is changed" in early.message

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.backup_controls._backup_usage_measurement is not None, timeout=_WAIT_MS
    )
    refused = window.backup_controls._early_recovery_capacity(
        root, planned_file_count=5, planned_bytes=1
    )
    assert not refused.allowed  # 2 measured + 5 planned > 3
    assert "file-count limit would be exceeded" in refused.message


@pytest.mark.parametrize(
    ("check", "walked"), [("walk_every_check", True), ("background_refresh", False)]
)
def test_the_write_check_follows_recovery_usage_check(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: str, walked: bool
) -> None:
    """0.8.20: a desktop write's check measures the folder as the automation service's
    does, under ``recovery_usage_check``. ``walk_every_check`` walks it for every write (a file
    another program put there is counted at once); ``background_refresh``, the default, answers
    from the last walk (here the background usage walk) plus what was allowed since, and refreshes
    the figures in the background: production's walk of 80,144 files took minutes before every
    Apply. The disk's free space is read live either way."""

    clear_recovery_usage_cache()
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(
        qtbot,
        tmp_path,
        defer=False,
        backup_directory=str(root),
        recovery_limit_mode="file_count",
        recovery_max_file_count=2,
        recovery_usage_check=check,
    )
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.backup_controls._backup_usage_measurement is not None, timeout=_WAIT_MS
    )
    (root / ("a" * 32) / "three.mp3").write_bytes(b"7")  # not journaled, not measured

    live = window.backup_controls.assess_recovery_capacity(
        root, planned_file_count=0, planned_bytes=0
    )

    if walked:
        assert live.current_file_count == 3
        assert not live.allowed
    else:
        assert live.current_file_count == 2
        assert live.allowed
        # A write that would pass the limit is decided by a fresh walk, which counts the file.
        refused = window.backup_controls.assess_recovery_capacity(
            root, planned_file_count=1, planned_bytes=1
        )
        assert refused.current_file_count == 3
        assert not refused.allowed
    clear_recovery_usage_cache()


# --- cache statistics and the recovery-attention inspection -----------------------------------


def test_cache_statistics_are_read_off_the_gui_thread(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    threads: list[threading.Thread] = []

    def statistics(_service: object) -> object:
        threads.append(threading.current_thread())
        return SimpleNamespace(
            total_cache_bytes=2048, record_count=3, cache_file_count=1, disk_free_percent=55.0
        )

    monkeypatch.setattr(CacheMaintenanceService, "statistics", statistics)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory, user_settings=UserSettings(), cache_dir=tmp_path / "cache", defer_startup_work=True
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]

    workspace = window.settings_workspace
    assert workspace.findChild(QWidget, "cacheSpaceStatusLabel") is None
    assert workspace.findChild(QWidget, "diskFreePercentIndicator") is None
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: bool(threads) and not window.maintenance_controller._cache_status_runner.busy,
        timeout=_WAIT_MS,
    )
    assert threads and all(thread is not threading.main_thread() for thread in threads)
    workspace.search_box.setText("Disk free")
    assert any(
        workspace.search_results.item(index).text().endswith("Disk free")
        for index in range(workspace.search_results.count())
    )
    assert workspace.findChild(QWidget, "cacheSpaceStatusLabel") is None
    assert workspace.findChild(QWidget, "diskFreePercentIndicator") is None

    disk = workspace.open_setting("library", "diskFreePercentIndicator")
    assert isinstance(disk, QProgressBar)
    assert workspace.current_group() == "library"
    assert disk.format() == "Disk free · 55.0%"
    status = workspace.findChild(QLabel, "cacheSpaceStatusLabel")
    assert status is not None and "3 records" in status.text()


def test_transaction_recovery_is_inspected_off_the_gui_thread(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    threads: list[threading.Thread] = []
    attention = object.__new__(RecoveryAttention)
    report = RecoveryAttentionReport((attention,))  # type: ignore[arg-type]

    def inspect(_service: object, **_options: object) -> RecoveryAttentionReport:
        threads.append(threading.current_thread())
        return report

    monkeypatch.setattr(RecoveryAttentionService, "inspect", inspect)
    window, _factory = _window(qtbot, tmp_path)
    shown: list[RecoveryAttentionReport] = []
    monkeypatch.setattr(window, "show_transaction_recovery_notice", shown.append)

    window.inspect_transaction_recovery_in_background()

    qtbot.waitUntil(lambda: shown == [report], timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert threads and threads[0] is not threading.main_thread()


# --- the Library's first page ---------------------------------------------------------------


def test_building_the_window_reads_the_library_page_once_after_the_model_itself(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.repositories import InventoryRepository

    _QueueReads([]).install(monkeypatch)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        for index in range(3):
            InventoryRepository(session).upsert_discovered_file(
                path=tmp_path / f"song-{index}.mp3",
                size_bytes=100,
                modified_time_ns=1,
                status="ok",
            )
        session.commit()
    reloads: list[int] = []
    real_reload = main_window_module.InventoryTableModel.reload

    def reload(model: object, **options: bool) -> None:
        if not getattr(model, "_reload_batches", 0):
            reloads.append(1)  # a reload that reads (one inside a batch only marks it due)
        # 0.8.60 (Library redesign): a sort reloads without counting an inventory change.
        real_reload(model, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(main_window_module.InventoryTableModel, "reload", reload)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)  # type: ignore[attr-defined]

    # One read for the filter and the sorts the views applied (seven reads before 0.7.74; 0.8.33:
    # the model no longer reads its first page before the build's batch as well).
    assert len(reloads) == 1
    assert window.inventory_model.rowCount() == 3
    assert (
        len(window.library_page.inventory_table.selectionModel().selectedRows()) == 1
    )  # still selected


def test_a_large_background_load_is_shown_at_once_from_cells_computed_on_the_worker(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.33 (part RA): what the rows show is computed on the read's worker; the GUI thread
    shows the model's rows at once (it filled 1,000 items per event-loop turn before)."""

    _QueueReads([_item(tmp_path, index) for index in range(35)]).install(monkeypatch)
    built_on: list[threading.Thread] = []
    real_build = review_records_module.build_review_queue_index

    def build(*args: object, **kwargs: object) -> object:
        built_on.append(threading.current_thread())
        return real_build(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(review_records_module, "build_review_queue_index", build)
    window, _factory = _window(qtbot, tmp_path)

    qtbot.waitUntil(
        lambda: window.review_page.review_filter_count.text() == "35 proposals", timeout=_WAIT_MS
    )  # type: ignore[attr-defined]
    assert window.review_page.review_model.rowCount() == 35
    assert built_on and all(thread is not threading.main_thread() for thread in built_on)
    assert window.review_page.review_table.isSortingEnabled()
    assert window.review_page.review_model.item(0, 0).text() == "track-0000.mp3"


def test_a_gui_draw_stops_a_chunked_fill_without_duplicating_rows(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(40)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() >= 10, timeout=_WAIT_MS)  # type: ignore[attr-defined]

    reads.items = [_item(tmp_path, index, title="Fresh") for index in range(3)]
    window.review_queue_controller.reload_review_queue()  # an action's own refresh, mid-fill
    # 0.7.96 part B: wait for the fresh read itself (a fixed 100 ms failed under the full
    # matrix's load, matrix-3 of wt96b), then give a stale chunk the time to land.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.review_page.review_filter_count.text() == "3 proposals", timeout=_WAIT_MS
    )
    qtbot.wait(100)  # type: ignore[attr-defined]

    assert window.review_page.review_model.rowCount() == 3
    assert window.review_page.review_filter_count.text() == "3 proposals"


def test_redrawing_unchanged_rows_in_place_touches_none_of_them(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(8)]).install(monkeypatch)
    window, _factory = _window(qtbot, tmp_path, defer=False)
    model = window.review_page.review_model

    def drawn() -> dict[str, object]:
        items = window._review_items
        return {items[source].path: model.cells[source] for source in model.rows}

    before = drawn()
    window.review_queue_controller.reload_review_queue()  # the same rows again (a visit to Review)
    again = drawn()
    assert [path for path, cells in again.items() if before[path] is not cells] == []

    changed = [_item(tmp_path, index) for index in range(8)]
    changed[3] = _item(tmp_path, 3, title="Retitled")
    reads.items = changed
    window.review_queue_controller.reload_review_queue()
    after = drawn()
    assert [path for path, cells in after.items() if again[path] is not cells] == [changed[3].path]
    assert window.review_page.review_model.rowCount() == 8
