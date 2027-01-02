"""0.8.5: the Review refresh. Decide fast, apply in batches, one write confirmation.

* The one write confirmation (``ui/write_confirmation.py``): problems first, one table of every
  change (tags and paths together), the steps folded, one button named for the action, Ctrl+Enter
  (never Enter) confirms. An Apply with a filename or folder change asks once, not twice.
* Approve then Apply records one "Approved" decision, not two (the session 1 audit's suspicion
  was real: Apply renewed an approval nothing had used yet).
* The apply bar applies every approved change not written yet as one batch.
* Review's keys (J, K, A, U, S, E, C, Ctrl+Enter) act only in Review and never in a text field.
* The evidence drawer is closed by default; "Always show evidence" is a saved setting.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)
from sqlalchemy import func, select
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.application.metadata_mutation import (
    ManagedID3Values,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.scope import ScanRoot
from beatneat.ui.help_topics import TOPIC_KEYS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_keys import REVIEW_KEYS, text_input_has_focus
from beatneat.ui.write_confirmation import (
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationPanel,
    WriteConfirmationSpec,
    change_count_title,
    confirm_write,
    spec_from_legacy,
)
from beatneat.ui.write_dialog import WriteDialogSpec

_WAIT_MS = 60_000


def _song(path: Path, title: str = "Old title", artist: str = "Old artist") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def _inspected(session_factory: SessionFactory, path: Path, title: str, artist: str) -> None:
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=title,
            artist=artist,
            album="Old album",
            album_artist=artist,
            track_number=1,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=2020,
            date="2020",
            genre="Rock",
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()


def _library(tmp_path: Path, count: int = 1) -> tuple[SessionFactory, list[Path]]:
    library = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    songs = []
    for index in range(count):
        song = _song(library / "incoming" / f"song-{index}.mp3")
        _seed_review_candidate(
            session_factory,
            song,
            title=f"Reviewed title {index}",
            artist="Reviewed artist",
            album="Reviewed album",
        )
        _inspected(session_factory, song, "Old title", "Old artist")
        songs.append(song)
    return session_factory, songs


def _approved_decisions(session_factory: SessionFactory) -> int:
    with session_factory() as session:
        return int(
            session.scalar(
                select(func.count())
                .select_from(ReviewDecisionModel)
                .where(ReviewDecisionModel.decision == "approved")
            )
            or 0
        )


def _wait_idle(qtbot: Any, window: MainWindow) -> None:
    qtbot.waitUntil(
        lambda: (
            window._cover_art_thread is None
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=_WAIT_MS,
    )


def _questions(monkeypatch: pytest.MonkeyPatch, answer: bool = True) -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def question(
        _parent: object, title: str, message: str, *_args: object
    ) -> QMessageBox.StandardButton:
        asked.append((title, message))
        return QMessageBox.StandardButton.Yes if answer else QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def _window(qtbot: Any, session_factory: SessionFactory, **settings: Any) -> MainWindow:
    window = MainWindow(session_factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    return window


# -- the one write confirmation ----------------------------------------------------------------


def _spec() -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title=change_count_title(2),
        summary="Tags change in 2 files and 1 file is renamed.",
        rows=(
            ChangeRow("Afterglow · Neon Atlas", "Album", "Summer Hits", "Afterglow"),
            ChangeRow("Afterglow · Neon Atlas", "File name", "01 - x.mp3", "x.mp3"),
            ChangeRow("Back Roads · The Copper Foxes", "Album date", "2003", "1978"),
        ),
        problems=("Left out: Estuary.mp3: it changed on disk. It stays in Review.",),
        unchanged=("the audio",),
        steps=("Check each file.", "Back up each file.", "Write and verify."),
        reversibility="Undo restores every file.",
    )


def test_the_confirmation_puts_problems_first_and_names_its_one_button(qtbot: Any) -> None:
    panel = WriteConfirmationPanel(_spec())
    qtbot.addWidget(panel)
    panel.resize(800, 600)
    panel.show()

    assert change_count_title(1) == "Apply 1 change"
    assert panel.title_label.text() == "Apply 2 changes"
    assert panel.confirm_button.text() == panel.title_label.text()
    assert panel.confirm_button.property("kind") == "write"
    assert panel.cancel_button.text() == "Cancel"
    # Problems, then the write summary, then one table of tags and paths together.
    assert panel.problems_label.isVisible()

    # 0.8.65: the summary is in the write band and the table in the list: compared in the panel.
    def top(widget: QWidget) -> int:
        return widget.mapTo(panel, widget.rect().topLeft()).y()

    assert top(panel.problems_label) < top(panel.summary_label) < top(panel.table)
    table = panel.table
    headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
    assert headers == ["Track", "Field", "Now", "After"]
    assert table.rowCount() == 3
    assert table.item(1, 0).text() == "Afterglow · Neon Atlas"  # a track's changes together
    # Every header sorts (0.8.65: every change, not only the page shown).
    assert table.horizontalHeader().sectionsClickable()
    assert table.horizontalHeader().isSortIndicatorShown()
    assert table.item(1, 1).text() == "File name"
    assert table.item(0, 2).font().strikeOut()
    # The steps are folded until asked for.
    assert panel.steps_label.isHidden()
    panel.steps_toggle.click()
    assert panel.steps_label.isVisible()
    assert "Undo restores every file." in panel.steps_label.text()
    # The plain text keeps the same order for assistive technology and the test adapters.
    text = _spec().plain_text()
    assert text.index("Problems:") < text.index("Exact changes:") < text.index("Unchanged:")
    assert "Afterglow · Neon Atlas · File name: 01 - x.mp3 → x.mp3" in text


def test_ctrl_enter_confirms_enter_never_does_and_escape_cancels(qtbot: Any) -> None:
    dialog = StructuredWriteDialog(_spec())
    qtbot.addWidget(dialog)
    dialog.open()
    qtbot.waitExposed(dialog)

    qtbot.keyClick(dialog.panel.table, Qt.Key.Key_Return)
    QApplication.processEvents()
    assert dialog.isVisible() and dialog.result() == 0
    dialog.panel.confirm_button.setFocus()
    qtbot.keyClick(dialog.panel.confirm_button, Qt.Key.Key_Return)
    QApplication.processEvents()
    assert dialog.isVisible()
    dialog._confirm_from_keyboard()  # what Ctrl+Enter (and the keypad's Ctrl+Enter) runs
    assert dialog.result() == StructuredWriteDialog.DialogCode.Accepted
    assert [shortcut.key().toString() for shortcut in dialog._shortcuts] == [
        "Ctrl+Return",
        "Ctrl+Enter",
    ]

    cancelled = StructuredWriteDialog(_spec())
    qtbot.addWidget(cancelled)
    cancelled.open()
    qtbot.waitExposed(cancelled)
    qtbot.keyClick(cancelled, Qt.Key.Key_Escape)
    assert cancelled.result() == StructuredWriteDialog.DialogCode.Rejected


def test_playlist_exception_requires_an_explicit_unchecked_choice(qtbot: Any) -> None:
    choice = "Leave these playlists unchanged"
    details = "C:/Music/Legacy.m3u - The new path cannot use the existing playlist encoding."
    dialog = StructuredWriteDialog(
        replace(_spec(), required_acknowledgement=choice, extra_details=details)
    )
    qtbot.addWidget(dialog)
    dialog.open()
    qtbot.waitExposed(dialog)
    check = dialog.findChild(QCheckBox, "writeRequiredAcknowledgement")
    assert check is not None and check.accessibleName() == choice
    assert not check.isChecked()
    assert details in dialog.spec.plain_text()
    assert not dialog.panel.confirm_button.isEnabled()
    dialog._confirm_from_keyboard()
    assert dialog.isVisible()
    check.click()
    assert dialog.panel.confirm_button.isEnabled()
    dialog._confirm_from_keyboard()
    assert dialog.result() == StructuredWriteDialog.DialogCode.Accepted


def test_an_older_write_spec_becomes_table_rows_and_asks_through_the_adapter(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = WriteDialogSpec(
        title="Undo last change",
        operation="Restore one file from its verified backup.",
        scope="C:/Music/song.mp3",
        changes=("Title: New → Old", "Restore: C:/Music/song.mp3"),
        unchanged=("Other files",),
        sequence=("Verify", "Restore"),
        reversibility="History keeps both.",
        confirm_label="Restore 1 file",
    )
    spec = spec_from_legacy(legacy)
    assert spec.rows[0] == ChangeRow("", "Title", "New", "Old", tooltip="Title: New → Old")
    assert spec.rows[1].after == "Restore: C:/Music/song.mp3" and not spec.rows[1].field
    assert spec.button_label == "Restore 1 file"
    asked = _questions(monkeypatch, answer=False)

    parent = QWidget()
    qtbot.addWidget(parent)
    assert not confirm_write(parent, legacy)
    assert asked == [("Undo last change", spec.plain_text())]


# -- one confirmation per Apply; one decision per approval -------------------------------------


def test_an_apply_that_renames_the_file_asks_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before 0.8.5 a filename or folder change asked a second time after the Apply preview."""

    session_factory, (song,) = _library(tmp_path)
    asked = _questions(monkeypatch)
    window = _window(
        qtbot,
        session_factory,
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        backup_directory=str(tmp_path / "backups"),
    )
    window.review_page.review_table.selectRow(0)
    window.review_page.approve_button.click()
    window.review_queue_controller.set_review_state_filter("approved")
    assert window.review_queue_controller.select_review_path(song)
    assert window.review_page.apply_file_changes_button.isEnabled()
    window.review_page.apply_file_changes_button.click()
    try:
        qtbot.waitUntil(lambda: bool(asked), timeout=20_000)
    except Exception:
        print(
            "STATUS",
            window.review_page.review_action_status.text(),
            window.review_page.review_action_status.toolTip(),
        )
        raise
    _wait_idle(qtbot, window)

    assert len(asked) == 1
    title, message = asked[0]
    assert title == "Apply 1 change"
    assert "File name: song-0.mp3 → Reviewed artist - Reviewed title 0.mp3" in message
    assert "Title: Old title → Reviewed title 0" in message
    target = song.with_name("Reviewed artist - Reviewed title 0.mp3")
    qtbot.waitUntil(target.exists, timeout=_WAIT_MS)
    assert ID3(target).getall("TIT2")[0].text == ["Reviewed title 0"]
    assert not song.exists()


def test_approve_then_apply_records_one_approved_decision(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, (song,) = _library(tmp_path)
    asked = _questions(monkeypatch)
    window = _window(
        qtbot,
        session_factory,
        path_update_mode="keep_current",
        backup_directory=str(tmp_path / "backups"),
    )
    window.review_page.review_table.selectRow(0)
    window.review_page.approve_button.click()
    assert _approved_decisions(session_factory) == 1
    window.review_queue_controller.set_review_state_filter("approved")
    assert window.review_queue_controller.select_review_path(song)
    window.review_page.apply_file_changes_button.click()
    qtbot.waitUntil(lambda: bool(asked), timeout=_WAIT_MS)
    _wait_idle(qtbot, window)
    qtbot.waitUntil(
        lambda: ID3(song).getall("TIT2")[0].text == ["Reviewed title 0"], timeout=_WAIT_MS
    )

    # The audit's double "Approved" was real: Apply renewed the approval it had just made.
    assert _approved_decisions(session_factory) == 1


def test_a_fresh_approval_is_reused_only_while_nothing_has_used_it(tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path)
    with session_factory() as session:
        candidate = IdentificationReviewRepository(session).list_current_candidates(song, limit=10)[
            0
        ]
    target = ReviewDecisionTarget(path=song, candidate_id=candidate.id)
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates((target,))
    # Unused and equal: the approval itself is the fresh authority.
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates(
            (target,), reuse_unused=True
        )
    assert _approved_decisions(session_factory) == 1
    # Without the desktop's reuse (the automation review.approve path) it still renews.
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates((target,))
    assert _approved_decisions(session_factory) == 2
    # Changed values always record a new decision.
    with session_factory() as session:
        latest = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)
    assert latest is not None
    changed = ReviewDecisionValues(
        title="Another title",
        artist=latest.proposed_artist,
        album=latest.proposed_album,
        date=latest.proposed_date,
        genre=latest.proposed_genre,
        composer=None,
        producer=None,
        publisher=None,
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates(
            (target,), values_by_candidate={candidate.id: changed}, reuse_unused=True
        )
    assert _approved_decisions(session_factory) == 3
    # An approval an execution snapshot was bound to (an earlier Apply used it) is renewed.
    with session_factory() as session:
        used = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)
    assert used is not None
    manifest = build_mutation_manifest(
        decision_id=used.id,
        source=SourceIdentity(
            path=song.resolve(), size_bytes=1, modified_time_ns=1, sha256_hex="a" * 64
        ),
        managed_values=ManagedID3Values(
            title=used.proposed_title,
            artist=used.proposed_artist,
            album_artist=used.proposed_artist,
            album=used.proposed_album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=song.parent.resolve(),
        target_relative_path=PureWindowsPath(song.name),
        backup_root=(tmp_path / "backups").resolve(),
    )
    with session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(
            manifest, MutationAuthorization(manifest.manifest_id, True, False, candidate.id)
        )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates(
            (target,), values_by_candidate={candidate.id: changed}, reuse_unused=True
        )
    assert _approved_decisions(session_factory) == 4


def test_undo_the_decision_withdraws_an_approval_not_written_yet(tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path)
    with session_factory() as session:
        candidate = IdentificationReviewRepository(session).list_current_candidates(song, limit=10)[
            0
        ]
    with session_factory.begin() as session:
        repository = IdentificationReviewRepository(session)
        assert not repository.withdraw_approval(song)  # nothing approved yet
        repository.approve_candidate(song, candidate.id)
    with session_factory.begin() as session:
        assert IdentificationReviewRepository(session).withdraw_approval(song)
    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        item = repository.get_queue_item(song)
        assert item is not None and item.review_state == ReviewState.REQUIRED.value
        assert repository.get_approved_decision(song, candidate.id) is None
        assert all(
            value.status == "proposed"
            for value in repository.list_current_candidates(song, limit=10)
        )
    # The approval's decision stays in History.
    assert _approved_decisions(session_factory) == 1


# -- the apply bar -----------------------------------------------------------------------------


def test_the_apply_bar_applies_every_approved_change_as_one_batch(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, songs = _library(tmp_path, count=3)
    asked = _questions(monkeypatch)
    window = _window(
        qtbot,
        session_factory,
        path_update_mode="keep_current",
        backup_directory=str(tmp_path / "backups"),
    )
    bar = window.review_workspace.apply_bar
    assert bar.isHidden()
    chips = window.review_workspace.filter_chips.buttons
    assert chips["decide"].text() == "To decide 3"

    for song in songs[:2]:
        assert window.review_queue_controller.select_review_path(song)
        window.review_page.approve_button.click()
    assert not bar.isHidden()
    assert bar.summary_label.text() == "Approved files: 2 ready to write"
    assert bar.show_button.text() == "Review the 2"
    assert bar.apply_button.text() == "Write 2 files…"
    assert bar.apply_button.property("kind") == "write"
    assert chips["approved"].text() == "Approved 2" and chips["decide"].text() == "To decide 1"
    # Home and Review count decisions. Apply still names the two approved songs.
    assert window.navigation_rail.count(Workspace.REVIEW) == 1
    assert window.home_workspace._decision_counts == (1, 2)

    # Review the 2: the queue lists the approved changes only.
    bar.show_button.click()
    assert window.review_page.review_model.rowCount() == 2
    window.review_queue_controller.set_review_state_filter("all")

    bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(asked), timeout=_WAIT_MS)
    _wait_idle(qtbot, window)
    qtbot.waitUntil(
        lambda: all(
            ID3(song).getall("TIT2")[0].text == [f"Reviewed title {index}"]
            for index, song in enumerate(songs[:2])
        ),
        timeout=_WAIT_MS,
    )

    assert [title for title, _message in asked] == ["Write 2 files"]
    assert "Title: Old title → Reviewed title 1" in asked[0][1]
    assert ID3(songs[2]).getall("TIT2")[0].text == ["Old title"]
    assert _approved_decisions(session_factory) == 2
    qtbot.waitUntil(lambda: bar.isHidden(), timeout=_WAIT_MS)


def test_apply_bar_names_the_missing_recovery_folder_and_opens_settings(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, songs = _library(tmp_path, count=1)
    window = _window(qtbot, factory, path_update_mode="keep_current", backup_directory=None)
    queue = window.review_queue_controller
    assert queue.select_review_path(songs[0])
    window.review_page.approve_button.click()
    bar = window.review_workspace.apply_bar
    assert "ready to write" not in bar.summary_label.text()
    assert "recovery folder" in bar.detail_label.text()
    assert not bar.apply_button.isEnabled()
    opened = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)
    bar.recovery_button.click()
    assert opened == ["backup_directory"]
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "Recovery")}
    )
    queue.render_review_apply_bar()
    assert bar.recovery_button.isHidden() and bar.apply_button.isEnabled()


def test_the_apply_bar_waits_in_safe_mode(qtbot: Any, tmp_path: Path) -> None:
    session_factory, songs = _library(tmp_path, count=2)
    window = _window(qtbot, session_factory, path_update_mode="keep_current")
    for song in songs:
        assert window.review_queue_controller.select_review_path(song)
        window.review_page.approve_button.click()
    window._safe_mode = True
    window.review_queue_controller.render_review_apply_bar()

    bar = window.review_workspace.apply_bar
    assert not bar.isHidden() and not bar.apply_button.isEnabled()
    assert "Safe Mode" in bar.apply_button.toolTip()
    assert "Safe Mode" in bar.detail_label.text()


# -- keyboard-first ----------------------------------------------------------------------------


def test_review_keys_act_in_review_only_and_never_in_a_text_field(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, count=3)
    window = _window(qtbot, session_factory, path_update_mode="keep_current")
    keyboard = window.review_keyboard
    sequences = sorted(shortcut.key().toString() for shortcut in keyboard.shortcuts)
    # 0.8.58 (option D): A, K and S decide (K keeps as is), P moves back and / searches.
    assert sequences == sorted(
        ["J", "P", "A", "K", "U", "S", "E", "C", "/", "Ctrl+Return", "Ctrl+Enter"]
    )
    # Help lists exactly these keys.
    assert [spec.keys for spec in TOPIC_KEYS["review"]] == [key.keys for key in REVIEW_KEYS]
    assert keyboard.enabled and all(shortcut.isEnabled() for shortcut in keyboard.shortcuts)

    window.review_queue_controller._select_review_row(0)
    assert keyboard.trigger("next")
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [1]
    assert keyboard.trigger("previous")
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [0]

    # A approves; U undoes the decision; S skips to the next proposal that needs one.
    approved_path = Path(window.review_queue_controller.review_item_at_row(0).path)
    assert keyboard.trigger("approve")
    window.review_queue_controller.set_review_state_filter("approved")
    assert window.review_queue_controller.select_review_path(approved_path)
    assert window.review_queue_controller.review_item_at_row(
        window.review_page.review_table.selectionModel().selectedRows()[0].row()
    ).review_state == (ReviewState.APPROVED.value)
    assert keyboard.trigger("undo_decision")
    assert window.review_page.review_action_status.text() == (
        "Decision undone. It waits under To decide. No file was changed."
    )
    window.review_queue_controller.set_review_state_filter("decide")
    assert window.review_queue_controller.select_review_path(approved_path)
    row = window.review_page.review_table.selectionModel().selectedRows()[0].row()
    assert (
        window.review_queue_controller.review_item_at_row(row).review_state
        == ReviewState.REQUIRED.value
    )
    window.review_queue_controller._select_review_row(0)
    next_path = window.review_queue_controller.review_item_at_row(1).path
    assert keyboard.trigger("skip")
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [0]
    assert window.review_queue_controller.review_item_at_row(0).path == next_path

    # E opens and closes the evidence.
    drawer = window.review_workspace
    assert not drawer.evidence_visible
    assert keyboard.trigger("evidence")
    assert drawer.evidence_visible
    assert keyboard.trigger("evidence")
    assert not drawer.evidence_visible

    # Never inside a text field: the filter box takes the letter.
    window.show()
    window.review_page.review_search_box.setFocus()
    QApplication.processEvents()
    if QApplication.focusWidget() is window.review_page.review_search_box:
        assert text_input_has_focus()
        before = window.review_page.review_table.selectionModel().selectedRows()
        assert not keyboard.trigger("next")
        assert window.review_page.review_table.selectionModel().selectedRows() == before
    assert text_input_has_focus(window.review_page.review_search_box)

    # Elsewhere the keys are off (a letter typed in Library's table searches it).
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    assert not keyboard.enabled
    assert not any(shortcut.isEnabled() for shortcut in keyboard.shortcuts)
    assert not keyboard.trigger("next")
    window.close()
    assert not keyboard.enabled


# -- evidence on demand ------------------------------------------------------------------------


def test_the_evidence_drawer_opens_on_demand_and_always_show_is_saved(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path)
    window = _window(qtbot, session_factory)
    workspace = window.review_workspace
    window.show()
    assert not workspace.evidence_visible
    assert window.review_page.review_candidate_combo.window() is window
    assert workspace.inspector_panel.isAncestorOf(window.review_page.review_candidate_combo)
    assert workspace.evidence_drawer.isAncestorOf(window.review_page.evidence_table)
    assert workspace.inspector_panel.isAncestorOf(window.review_page.approve_button)

    window.review_page.review_see_evidence_button.setEnabled(True)
    window.review_page.review_see_evidence_button.click()
    assert workspace.evidence_visible
    workspace.close_evidence_button.click()
    assert not workspace.evidence_visible

    workspace.always_show_evidence_checkbox.click()
    assert workspace.evidence_visible
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.review_evidence_drawer == "always"
    assert (
        window.settings_controls.review_evidence_settings.values()["review_evidence_drawer"]
        == "always"
    )

    second = MainWindow(session_factory, user_settings=saved)
    qtbot.addWidget(second)
    assert second.review_workspace.evidence_visible
    assert second.review_workspace.always_show_evidence_checkbox.isChecked()


def test_evidence_meter_uses_the_proposals_displayed_confidence(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.window_widgets import MatchScoreBar

    session_factory, _songs = _library(tmp_path, count=2)
    window = _window(qtbot, session_factory)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    page = window.review_page
    window.review_queue_controller._select_review_row(0)
    window.review_workspace.set_evidence_visible(True)

    meter = window.findChild(MatchScoreBar, "reviewEvidenceConfidenceMeter")
    assert meter is not None and meter.isVisibleTo(window)
    text = page.review_proposal_confidence.text()
    assert text == page.review_evidence_confidence.text()
    assert meter.score() == float(text.split("%", 1)[0]) / 100
    assert meter.width() == 64

    window.review_selection_controller.update_review_proposal_header(None)
    assert meter.score() is None


@pytest.mark.parametrize("letters", [False, True])
def test_the_proposal_shows_its_song_its_place_and_why(
    qtbot: Any, tmp_path: Path, letters: bool
) -> None:
    session_factory, _songs = _library(tmp_path, count=2)
    window = _window(qtbot, session_factory, review_garbled_letters=letters)
    window.review_queue_controller._select_review_row(1)

    assert window.review_page.review_proposal_title.text() == "Old title"
    assert window.review_page.becomes.text().startswith("becomes Reviewed title")
    assert window.review_page.review_proposal_artist.text() == "Reviewed artist"
    assert window.review_page.review_proposal_position.text() == "2 of 2"
    confidence = window.review_page.review_proposal_confidence.text()
    assert "%" in confidence
    assert confidence == window.review_page.review_evidence_confidence.text()
    # 0.8.25 (part W): the why has its own area at the bottom of the proposal.
    why = window.findChild(QFrame, "reviewWhyPanel")
    assert why is window.review_page.review_why_panel
    window.review_workspace.set_why_expanded(True)
    assert why.shown is not None and why.verdict.text()
    assert window.review_page.reject_button.text() == "Keep as is"
    # 0.8.58 (option D): Approve, Keep as is and Skip, with A, K and S in their tooltips.
    assert window.review_page.review_skip_button.text() == "Skip"
    assert "(S)" in window.review_page.review_skip_button.toolTip()
    assert "(A)" in window.review_page.approve_button.toolTip()
    assert "(K)" in window.review_page.reject_button.toolTip()
    more = {
        action.text()
        for action in window.review_page.group_tools_button.menu().actions()
        if action.isVisible()
    }
    assert ("Fix garbled letters…" in more) is letters
    assert {"Apply the selected changes…", "Rename only…", "Research again"} <= more
    assert window.review_page.approve_menu_button.menu() is not None
    approve_menu = [
        action.text()
        for action in window.review_page.approve_menu_button.menu().actions()
        if action.isVisible()
    ]
    expected = ["Approve and apply now…", "Edit proposal values…"]
    if letters:
        expected.append("Fix garbled letters…")
    assert approve_menu == expected
    # Research is an action of the proposal (the evidence drawer's Research again too).
    assert window.review_page.review_research_button.isEnabled()
    title = window.findChild(QLabel, "reviewProposalTitle")
    assert title is window.review_page.review_proposal_title
    assert (
        window.findChild(QPushButton, "reviewSkipButton") is window.review_page.review_skip_button
    )


def test_saving_always_show_evidence_in_settings_opens_the_drawer(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path)
    window = _window(qtbot, session_factory)
    combo = window.settings_controls.review_evidence_settings.controls["review_evidence_drawer"]
    assert combo.objectName() == "reviewEvidenceDrawerComboBox"
    assert [combo.itemData(index) for index in range(combo.count())] == ["on_demand", "always"]
    assert not window.review_workspace.evidence_visible

    combo.setCurrentIndex(combo.findData("always"))
    window.save_settings()

    assert window._user_settings.review_evidence_drawer == "always"
    assert window.review_workspace.evidence_visible
    assert window.review_workspace.always_show_evidence_checkbox.isChecked()
