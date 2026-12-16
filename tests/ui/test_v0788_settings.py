"""Desktop for 0.7.88 part A: Settings > Safety proposes a recovery limit from the recovery
volume (Proposed: N GiB, Use Proposed, a confirmation above it, Follow the proposal), and the
library coverage (Settings > Library rows, Check Coverage; since 0.8.61 Home lists the rescan
and the due check, and the Library page shows no notice)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
)

from beatneat.application.recovery_capacity import (
    RecoveryUsageMeasurement,
    recovery_root_key,
)
from beatneat.application.recovery_usage import recovery_journal_mark
from beatneat.application.settings_profile import V0788A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import scan_controller
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

GIB = 1024**3
TIB = 1024**4

# field -> (widget type, object name, row label, tab, a changed value)
_ROWS: dict[str, tuple[type, str, str, str, object]] = {
    "recovery_limit_sizing": (
        QComboBox,
        "recoveryLimitSizingComboBox",
        "Recovery limit sizing",
        "safety",
        "follow_proposal",
    ),
    "recovery_limit_proposal_share_percent": (
        QSpinBox,
        "recoveryLimitProposalShareSpinBox",
        "Proposal share of free space",
        "safety",
        30,
    ),
    "library_rescan_after_rule_change": (
        QComboBox,
        "libraryRescanAfterRuleChangeComboBox",
        "Rescan after a rule change",
        "library",
        "automatic",
    ),
    "library_coverage_check_days": (
        QSpinBox,
        "libraryCoverageCheckDaysSpinBox",
        "Coverage check",
        "library",
        30,
    ),
}


def _window(
    qtbot: Any, tmp_path: Path, settings: UserSettings | None = None
) -> tuple[MainWindow, Any]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    if settings is not None:
        with session_factory() as session:
            UserSettingsRepository(session).save(settings)
            session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _saved(session_factory: Any) -> UserSettings:
    with session_factory() as session:
        return UserSettingsRepository(session).load()


def _label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            return label.text() if isinstance(label, QLabel) else None
        parent = parent.parentWidget()
    return None


def _measurement(**overrides: Any) -> RecoveryUsageMeasurement:
    values: dict[str, Any] = {
        "root_key": "x:\\recovery",
        "file_count": 1_000,
        "total_bytes": 8 * GIB,
        "disk_total_bytes": TIB,
        "disk_free_bytes": 512 * GIB,
        "started_monotonic": 0.0,
        "finished_monotonic": 0.0,
        "volume": "X:",
    }
    values.update(overrides)
    return RecoveryUsageMeasurement(**values)


def _measured_window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    """A window whose backup directory has a provably current background measurement (so
    a limit change judges it again without walking the folder)."""

    recovery = tmp_path / "recovery"
    recovery.mkdir()
    window, session_factory = _window(qtbot, tmp_path, UserSettings(backup_directory=str(recovery)))
    measurement = _measurement(
        root_key=recovery_root_key(recovery),
        journal_mark=recovery_journal_mark(session_factory),
        started_monotonic=time.monotonic(),
        finished_monotonic=time.monotonic(),
    )
    window.backup_controls._backup_usage_runner.discard()
    window.backup_controls._backup_usage_measurement = measurement
    window.backup_controls._show_backup_usage(measurement)
    return window, session_factory


def test_the_settings_have_a_reference_and_details_with_an_example() -> None:
    assert set(_ROWS) == set(V0788A_PROFILE_FIELDS)
    for field, (_kind, object_name, label, tab, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (tab, object_name, label)
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    assert SETTING_DETAILS["recovery_limit_sizing"].option_values() == {
        "manual",
        "follow_proposal",
    }
    assert SETTING_DETAILS["library_rescan_after_rule_change"].option_values() == {
        "propose",
        "automatic",
    }
    assert "FLAC, WMA and APE" in SETTING_DETAILS["library_rescan_after_rule_change"].example
    assert "Above the proposed limit" in [
        option.name for option in SETTING_DETAILS["recovery_max_bytes"].options
    ]


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (kind, object_name, label, _tab, changed) in _ROWS.items():
        control = window.findChild(kind, object_name)
        assert control is not None, object_name
        assert _label(control) == label
        assert control.accessibleName()
        if isinstance(control, QComboBox):
            assert control.currentData() == getattr(defaults, field)
            recommended = [
                control.itemData(index)
                for index in range(control.count())
                if "Recommended" in control.itemText(index)
            ]
            assert recommended == [getattr(defaults, field)]
            control.setCurrentIndex(control.findData(changed))
        else:
            assert control.value() == getattr(defaults, field)
            control.setValue(int(changed))  # type: ignore[call-overload]

    window.save_settings()
    saved = _saved(session_factory)
    for field, (_kind, _name, _label_text, _tab, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    values = {
        **reloaded.settings_controls.recovery_limit_settings.values(),
        **reloaded.settings_controls.library_coverage_settings.values(),
    }
    assert values == {field: changed for field, (_k, _n, _l, _t, changed) in _ROWS.items()}


def test_safety_shows_the_proposal_and_use_proposed_sets_it(qtbot: Any, tmp_path: Path) -> None:
    plain, _plain_factory = _window(qtbot, tmp_path / "plain")
    assert not plain.settings_controls.recovery_limit_settings.use_proposed_button.isEnabled()
    window, _factory = _measured_window(qtbot, tmp_path)
    group = window.settings_controls.recovery_limit_settings

    # 8 GiB + 50% of (512 GiB free - 51.2 GiB reserve) = 238.4 GiB, rounded down.
    assert group.proposal_label.text() == (
        "Proposed: 230 GiB (based on 512.0 GiB free on X:, keeping 5% free) · 28,000 files"
    )
    assert "never use all" in group.proposal_label.toolTip()
    assert group.use_proposed_button.isEnabled()
    group.share.setValue(25)
    assert group.proposal_label.text().startswith("Proposed: 120 GiB")
    group.share.setValue(50)
    group.use_proposed_button.click()
    assert window.settings_controls.recovery_max_gib_setting.value() == 230
    assert window.settings_controls.recovery_max_file_count_setting.value() == 28_000

    group.sizing.setCurrentIndex(group.sizing.findData("follow_proposal"))
    assert not window.settings_controls.recovery_max_gib_setting.isEnabled()
    assert "enforced now" in group.proposal_label.text()
    assert "follow the proposal" in window.settings_controls.recovery_limit_status.text()
    assert not group.use_proposed_button.isEnabled()

    window.backup_controls._on_backup_usage_failed("backup_usage", "The network path was not found")
    assert group.proposal_label.text().startswith("No proposed limit: the recovery folder")


@pytest.mark.parametrize(
    ("decision", "saved_gib"),
    [("cancel", 5), ("keep", 300), ("use_proposed", 230)],
)
def test_saving_a_limit_above_the_proposal_asks_first(
    qtbot: Any, tmp_path: Path, decision: str, saved_gib: int
) -> None:
    window, session_factory = _measured_window(qtbot, tmp_path)
    asked: list[tuple[str, str, bool, bool]] = []

    def ask(_parent: Any, title: str, text: str, *, strong: bool, can_use: bool) -> str:
        asked.append((title, text, strong, can_use))
        return decision

    window.settings_controls.recovery_limit_settings.ask = ask  # type: ignore[assignment]
    window.settings_controls.recovery_max_gib_setting.setValue(300)

    window.save_settings()

    ((title, text, strong, can_use),) = asked
    assert title == "Recovery Limit Above the Proposal" and not strong and can_use
    assert "Proposed: 230 GiB" in text
    assert _saved(session_factory).recovery_max_bytes == saved_gib * GIB
    assert _saved(session_factory).backup_directory == str(tmp_path / "recovery")
    if decision == "cancel":
        assert window.settings_save_status.text().startswith("Not saved · the recovery limit")
    # Saving again without changing a recovery value asks nothing.
    asked.clear()
    window.save_settings()
    assert asked == [] or decision == "cancel"


def test_a_limit_the_volume_cannot_hold_warns_strongly(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _measured_window(qtbot, tmp_path)
    seen: list[bool] = []
    window.settings_controls.recovery_limit_settings.ask = (  # type: ignore[assignment]
        lambda _p, title, _t, *, strong, can_use: seen.append(strong) or "keep"
    )
    window.settings_controls.recovery_max_gib_setting.setValue(2_000)
    window.save_settings()
    assert seen == [True]
    assert _saved(session_factory).recovery_max_bytes == 2_000 * GIB


def test_an_exact_byte_limit_survives_a_save(qtbot: Any, tmp_path: Path) -> None:
    exact = 1536 * 1024**2  # 1.5 GiB, set through settings.update
    window, session_factory = _window(qtbot, tmp_path, UserSettings(recovery_max_bytes=exact))
    assert window.settings_controls.recovery_max_gib_setting.value() == 2
    window.save_settings()
    assert _saved(session_factory).recovery_max_bytes == exact
    window.settings_controls.recovery_max_gib_setting.setValue(3)
    window.save_settings()
    assert _saved(session_factory).recovery_max_bytes == 3 * GIB


def test_the_rescan_scans_exactly_the_roots_that_need_it(qtbot: Any, tmp_path: Path) -> None:
    """0.8.61: Home's Scan library roots (the Library page's notice is gone) scans exactly the
    roots the status names, and nothing before a rescan is needed."""

    window, _factory = _window(qtbot, tmp_path)
    assert not hasattr(window.library_page, "library_coverage_notice")
    music = tmp_path / "Music"
    status = {
        "needed": True,
        "policy": "propose",
        "message": "1 of 1 library root(s) need a rescan.",
        "roots_to_scan": [{"path": str(music), "recursive": True}],
        "next_steps": [],
        "coverage_check": {"due": False, "message": "Off."},
    }
    started: list[tuple[Any, ...]] = []
    window.scan_controller.start_scan_scope = lambda roots, files, *, scope_label: started.append(  # type: ignore[method-assign]
        (tuple(roots), files, scope_label)
    )

    window.scan_controller.scan_roots_needing_rescan()
    assert started == []

    window.scan_controller.show_library_coverage_status(status)
    window.scan_controller.scan_roots_needing_rescan()

    ((roots, files, _label_text),) = started
    assert [(root.path, root.recursive) for root in roots] == [(music, True)] and files == ()
    # A whole scan clears the need: nothing is scanned again.
    window.scan_controller.show_library_coverage_status({**status, "needed": False})
    window.scan_controller.scan_roots_needing_rescan()
    assert len(started) == 1


def test_automatic_rescans_start_only_when_idle(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    started: list[Any] = []
    window.scan_controller.start_scan_scope = lambda roots, files, *, scope_label: started.append(
        roots
    )  # type: ignore[method-assign]
    status = {
        "needed": True,
        "policy": "automatic",
        "message": "needed",
        "roots_to_scan": [{"path": str(tmp_path), "recursive": True}],
        "coverage_check": {"due": False},
    }
    window._safe_mode = True
    window.scan_controller.show_library_coverage_status(status)
    assert started == []
    window._safe_mode = False
    window.scan_controller.show_library_coverage_status(status)
    assert len(started) == 1


def test_check_coverage_runs_the_audit_in_the_background(qtbot: Any, tmp_path: Path) -> None:
    music = tmp_path / "Music"
    (music / "Album").mkdir(parents=True)
    (music / "Album" / "01.flac").write_bytes(b"\0" * 16)
    window, _factory = _window(qtbot, tmp_path)
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.scope import ScanRoot

    with window._session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        session.commit()
    shown: list[dict[str, Any]] = []
    window.ask_coverage_audit = lambda _parent, result: shown.append(result) or "close"  # type: ignore[assignment]

    window.settings_controls.library_coverage_settings.check_button.click()
    assert window.settings_controls.library_coverage_settings.check_button.text() == "Cancel Check"
    qtbot.waitUntil(lambda: bool(shown), timeout=10_000)

    assert shown[0]["missing_count"] == 1
    assert (
        window.settings_controls.library_coverage_settings.check_button.text() == "Check Coverage…"
    )
    assert (
        "1 never in the Library" in window.settings_controls.library_coverage_settings.status.text()
    )


def test_library_coverage_finishes_before_its_settings_rows_exist(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = "One supported file has never been in the Library."
    start = TaskRunner.start
    monkeypatch.setattr(
        TaskRunner,
        "start",
        lambda runner, phase, work: phase == "audit" and start(runner, phase, work),
    )
    monkeypatch.setattr(
        scan_controller,
        "audit_library_coverage",
        lambda *_args, **_kwargs: {"complete": True, "summary": summary, "next_steps": []},
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "library-coverage.sqlite3")),
        user_settings=UserSettings(library_coverage_check_days=33),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    settings_button = "checkLibraryCoverageButton"
    assert workspace.findChild(QPushButton, settings_button) is None
    assert workspace.findChild(QSpinBox, "libraryCoverageCheckDaysSpinBox") is None

    shown: list[dict[str, Any]] = []
    window.ask_coverage_audit = lambda _parent, result: shown.append(result) or "close"  # type: ignore[assignment]
    # 0.8.61: Home's Check coverage starts it (the Library page's notice is gone).
    scan = window.scan_controller
    scan.toggle_library_coverage_audit()
    assert scan.coverage_check_running
    qtbot.waitUntil(lambda: len(shown) == 1, timeout=10_000)
    assert not scan.coverage_check_running
    assert workspace.findChild(QPushButton, settings_button) is None

    button = workspace.open_setting("library", settings_button)
    assert isinstance(button, QPushButton)
    assert workspace.current_group() == "library"
    assert button.text() == "Check Coverage…"
    status = workspace.findChild(QLabel, "libraryCoverageStatus")
    assert status is not None and status.text() == summary
    assert window.settings_form.settings_from_controls().library_coverage_check_days == 33


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "proposal",
            "Backups and recovery · Advanced  \N{RIGHTWARDS ARROW}  Recovery limit sizing",
        ),
        (
            "free space",
            "Backups and recovery · Advanced  \N{RIGHTWARDS ARROW}  Proposal share of free space",
        ),
        (
            "new format",
            "Library and scanning · Advanced  \N{RIGHTWARDS ARROW}  Rescan after a rule change",
        ),
        ("missing files", "Library and scanning · Advanced  \N{RIGHTWARDS ARROW}  Coverage check"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]
