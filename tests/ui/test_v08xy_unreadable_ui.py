"""Part Y in the desktop (0.8.x, unreleased): the two settings, Library health's fingerprint lines,
the Unreadable files list, the About box and the read-only banner follow-ups.

Synthetic data and fake services only; no real library.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QWidget

from beatneat import LICENSE_NOTICE
from beatneat.application.unreadable_files import HealthFingerprints
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import unreadable_files_dialog as dialog_module
from beatneat.ui.about_dialog import AboutDialog
from beatneat.ui.help_panel import HelpPanel
from beatneat.ui.home_health import HomeHealthPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog
from beatneat.ui.unreadable_flow import removal_confirmation, row_words
from beatneat.ui.writer_takeover import API_SERVER_KIND, TakeoverRoute


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def test_the_two_settings_have_rows_with_their_choices(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    try:
        words = window.findChild(QComboBox, "contentPersonalNameWordsComboBox")
        retry = window.findChild(QComboBox, "fingerprintRetryOutdatedComboBox")
        assert words is not None and retry is not None
        assert [words.itemData(index) for index in range(words.count())] == [
            "untagged_only",
            "always",
            "off",
        ]
        assert words.currentData() == "untagged_only" and retry.currentData() == "automatic"
        assert "Recommended" in words.itemText(0) and "Recommended" in retry.itemText(0)
        values = window.settings_controls.v08xy_group().values()
        assert values == {
            "content_personal_name_words": "untagged_only",
            "fingerprint_retry_outdated_failures": "automatic",
            "plex_merge_split_albums_after_writes": "automatic",
        }
        splits = window.findChild(QComboBox, "plexMergeSplitAlbumsComboBox")
        assert splits is not None and splits.currentData() == "automatic"
        assert [splits.itemData(index) for index in range(splits.count())] == [
            "automatic",
            "ask",
            "off",
        ]
        for combo in (words, retry, splits):
            for index in range(combo.count()):
                assert "(" not in combo.itemText(index).split("·")[0]  # no rule codes
    finally:
        window.close()


def test_library_health_shows_the_fingerprint_lines_only_when_needed(qtbot: Any) -> None:
    panel = HomeHealthPanel()
    qtbot.addWidget(panel)
    panel.show()
    facts = HealthFingerprints(
        outdated=210,
        outdated_paths=("D:\\Music\\a.mp3",),
        unreadable=61,
        by_kind={"drm_protected": 24, "not_audio": 37},
    )
    panel.set_fingerprint_lines(facts.outdated_line, facts.unreadable_line)

    assert panel.retry_line.isVisible() and panel.unreadable_line.isVisible()
    assert panel.retry_line.text() == (
        "210 files failed to fingerprint on an older version of BeatNeat"
    )
    assert panel.unreadable_line.text() == "61 files BeatNeat can't read (24 copy-protected)"
    retried: list[bool] = []
    shown: list[bool] = []
    panel.retry_fingerprints_requested.connect(lambda: retried.append(True))
    panel.unreadable_requested.connect(lambda: shown.append(True))
    panel.retry_button.click()
    panel.unreadable_button.click()
    assert retried == [True] and shown == [True]
    off = HealthFingerprints(outdated=3, retry_offered=False)
    panel.set_fingerprint_lines(off.outdated_line, off.unreadable_line)
    assert not panel.retry_line.isVisible() and not panel.unreadable_line.isVisible()


class _Service:
    """A stand-in automation service for the Unreadable files list."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.calls: list[str] = []
        self.executed: list[tuple[list[Path], str]] = []

    def list_unreadable_files(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append("list")
        return {"count": len(self.items), "items": self.items, "removable_count": 1}

    def preview_unreadable_recycle(self, paths: list[Path]) -> dict[str, Any]:
        self.calls.append("preview")
        companion = str(Path(self.items[0]["path"]).with_suffix(".lrc"))
        return {
            "items": [
                {
                    **self.items[0],
                    "status": "ready",
                    "copy": self.items[0]["copy"],
                    "companion_paths": [companion],
                },
            ],
            "companions": [{"path": companion, "destination": "managed_recovery"}],
            "confirmation_id": "c" * 64,
        }

    def execute_unreadable_recycle(
        self, paths: list[Path], *, confirmation_id: str, **_kwargs: Any
    ) -> dict[str, Any]:
        self.executed.append((paths, confirmation_id))
        return {
            "removed_count": len(paths),
            "kept": [],
            "failed": [],
            "companion_completed": [{"path": str(path.with_suffix(".lrc"))} for path in paths],
        }


ITEMS = [
    {
        "path": "D:\\Music\\Old\\Your Artist - Song A.wma",
        "kind": "drm_protected",
        "decoded_share": None,
        "status": "removable",
        "copy": "D:\\Music\\Your Artist\\01 Song A.mp3",
        "copies": [{"path": "D:\\Music\\Your Artist\\01 Song A.mp3"}],
        "name_agrees": True,
        "title": "Song A",
    },
    {
        "path": "D:\\Music\\Mixed\\Your Artist - Song A.mp3",
        "kind": "not_audio",
        "decoded_share": 0.0,
        "status": "name_tags_disagree",
        "copy": None,
        "copies": [{"path": "D:\\Music\\Your Artist\\02 Song B.mp3"}],
        "name_agrees": False,
        "name_title": "Song A",
        "title": "Song B",
    },
]


def test_the_unreadable_list_removes_what_has_a_readable_copy(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    service = _Service(ITEMS)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    monkeypatch.setattr(window.backup_controls, "ensure_removal_location", lambda _paths: True)
    confirmations: list[Any] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        confirmations.append(spec)
        return True

    monkeypatch.setattr(dialog_module, "confirm_write", confirm)
    try:
        dialog = UnreadableFilesDialog(window)
        qtbot.addWidget(dialog)
        dialog.show()
        dialog.refresh()
        qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=5_000)
        assert dialog.table.item(0, 1).text() == "Copy-protected (DRM)"
        assert dialog.table.item(1, 4).text() == "Name and tags disagree"
        assert "Copy-protected (DRM)" in dialog.table.item(0, 0).toolTip()
        remove = dialog.findChild(QPushButton, "unreadableRemoveButton")
        assert remove is not None and remove.isEnabled() and remove.text() == "Remove 1 file…"
        assert remove.property("kind") == "remove"
        remove.click()
        qtbot.waitUntil(lambda: bool(service.executed), timeout=5_000)
        qtbot.waitUntil(lambda: service.calls.count("list") >= 2, timeout=5_000)
        (spec,) = confirmations
        assert spec.kind == "remove" and spec.title == "Remove 1 unreadable file"
        assert "Verified companion recovery" in spec.plain_text()
        assert str(Path(ITEMS[0]["path"]).with_suffix(".lrc")) in dialog.status.toolTip()
        assert service.executed[0][1] == "c" * 64
        assert service.executed[0][0] == [Path(ITEMS[0]["path"])]
        dialog.shutdown()
    finally:
        window.close()


def test_the_words_of_the_list_and_the_confirmation_show_no_codes() -> None:
    words = row_words(ITEMS[0])
    assert words == (
        "Your Artist - Song A.wma",
        "Copy-protected (DRM)",
        "01 Song A.mp3",
        "Not checked",
        "Has a readable copy",
    )
    spec = removal_confirmation(
        {
            "items": [
                {**ITEMS[0], "status": "ready"},
                {**ITEMS[1], "status": "refused", "reason": "name_tags_disagree"},
            ]
        }
    )
    text = spec.plain_text()
    assert "Recycle Bin" in text and "managed recovery" in text
    assert "its name names another song than its tags" in text
    for code in ("drm_protected", "name_tags_disagree", "not_audio", "_"):
        assert code not in spec.title and code not in spec.summary


def test_about_explains_the_public_stage_without_changing_version(qtbot: Any, monkeypatch) -> None:
    import beatneat
    from beatneat.ui import about_dialog

    stage = beatneat.RELEASE_STAGE or "Preview"
    monkeypatch.setattr(about_dialog, "RELEASE_STAGE", stage)
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    notice = dialog.findChild(QLabel, "aboutReleaseNotice")
    assert notice is not None and notice.wordWrap()
    assert stage in notice.text()
    assert "on a copy" in notice.text() and "report for help" in notice.text()
    assert beatneat.__version__ in dialog.findChild(QLabel, "aboutVersion").text()
    monkeypatch.setattr(about_dialog, "RELEASE_STAGE", "")
    stable = AboutDialog()
    qtbot.addWidget(stable)
    assert stable.findChild(QLabel, "aboutReleaseNotice") is None
    assert beatneat.__version__ in stable.findChild(QLabel, "aboutVersion").text()


def test_the_about_box_states_the_license(qtbot: Any) -> None:
    panel = HelpPanel()
    qtbot.addWidget(panel)
    # 0.8.59: About is in Help's More menu.
    assert panel.about_action.text() == "About BeatNeat"
    panel.about_action.trigger()
    dialog = panel._about
    assert isinstance(dialog, AboutDialog)
    qtbot.addWidget(dialog)
    notice = dialog.findChild(QLabel, "aboutNotice")
    assert notice is not None and notice.text() == LICENSE_NOTICE
    version = dialog.findChild(QLabel, "aboutVersion")
    assert version is not None and "GPL-3.0-or-later" in version.text()
    dialog.close()


@dataclass
class _Writer:
    state: str = "read_only"
    holder: str | None = None
    recovery_error: str | None = None
    holder_record: LeaseHolder | None = None


def test_the_read_only_banner_says_who_writes_and_folds_the_refusals(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    try:
        record = LeaseHolder(API_SERVER_KIND, 4242, f"{socket.gethostname()}:4242:abcd1234")
        writer = _Writer(holder=record.describe(), holder_record=record)
        route = TakeoverRoute(record, True, "Take over", "")
        banners = window.banners
        banners.follow_writer(writer, route)
        banner = banners.banner("writer")
        assert banner is not None
        assert banner.title() == "Read-only: the automation server on this computer is writing"
        assert "4242" not in banner.title() and socket.gethostname() not in banner.title()
        assert record.describe() in banner.text()  # the details hold the process and the id
        assert banner.findChild(QPushButton, "readOnlyTakeOverButton") is not None

        banners.write_refused("Not approved · read-only: the automation server is writing.")
        banners.write_refused("Not saved · read-only: the automation server is writing.")

        assert banners.banner("write-refused") is None
        folded = banners.banner("writer")
        assert folded is not None and folded.text().startswith("Not saved · read-only")
        assert "Not approved" not in folded.text()
        # A dismissed read-only banner comes back with the next refusal.
        folded.dismiss()
        banners.write_refused("Not approved · read-only: the automation server is writing.")
        assert banners.banner("writer") is not None
        # Once the window may write, a refusal is its own Change refused banner again.
        writer.state = "ready"
        banners.follow_writer(writer, route)
        banners.write_refused("Change refused for another reason.")
        assert banners.banner("write-refused") is not None
        another = LeaseHolder(API_SERVER_KIND, 7, "elsewhere:7:token")
        writer.state = "read_only"
        writer.holder_record = another
        banners.follow_writer(writer, TakeoverRoute(another, False, "", "Not here."))
        elsewhere = banners.banner("writer")
        assert elsewhere is not None
        assert (
            elsewhere.title() == "Read-only: the automation server on another computer is writing"
        )
    finally:
        window.close()


def test_the_folded_refusal_drops_the_reason_the_title_says() -> None:
    from beatneat.ui.window_banners import compact_refusal

    full = (
        "Not approved · read-only: the automation server is writing. Take over writing to "
        "approve here, or approve through the server."
    )
    assert compact_refusal(full) == (
        "Not approved · Take over writing to approve here, or approve through the server."
    )
    assert compact_refusal("Change refused for another reason.") == (
        "Change refused for another reason."
    )
