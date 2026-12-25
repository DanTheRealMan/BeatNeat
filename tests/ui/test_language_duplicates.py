"""The Duplicates trial keeps the saved layout, choices and evidence stable."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import duplicates_compare_dialogs as questions
from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "test.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _page(qtbot: Any, factory: SessionFactory) -> DuplicatesWorkspace:
    def unused(*args: object) -> None:
        pytest.fail("Unexpected duplicate operation")

    page = DuplicatesWorkspace(factory, DuplicatesCallbacks(*([unused] * 8)))
    qtbot.addWidget(page)
    return page


@pytest.mark.parametrize(
    "language,compare,song",
    [
        ("en", "Compare copies", "Song"),
        ("de", "Kopien vergleichen", "Titel"),
        ("fr", "Comparer les copies", "Morceau"),
        ("es", "Comparar copias", "Canción"),
    ],
)
def test_groups_keep_their_column_ids_and_actions(
    qtbot: Any, factory: SessionFactory, language: str, compare: str, song: str
) -> None:
    order = Qt.SortOrder.DescendingOrder
    with using_catalog(load_catalog(language)):
        page = _page(qtbot, factory)
        assert page.compare_button.text() == compare
        assert page.group_model.horizontalHeaderItem(0).text() == song
        if language != "en":
            assert page.accessibleName() != "Duplicates workspace"
            assert page.tabs.tabText(0) != "Groups of copies"
            assert "Compare the library" not in page.compare_button.toolTip()
            assert "Back to" not in page.step_back.text()
        chosen: list[str] = []
        page.step_action_requested.connect(chosen.append)
        page.set_step_status(0, 2500, 1600, done=False)
        assert display_number(1600) in page.step_apply.text()
        assert display_number(2500) in page.step_status.text()
        page.step_skip.click()
        assert chosen == ["skip"]
        page.group_list.setColumnWidth(0, 317)
        page.group_list.sortByColumn(1, order)
        page.group_preferences.flush()
    restored = _page(qtbot, factory)
    assert restored.group_list.columnWidth(0) == 317
    assert restored.group_list.horizontalHeader().sortIndicatorSection() == 1
    assert restored.group_list.horizontalHeader().sortIndicatorOrder() == order


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_paused_progress_and_supplied_reason(language: str) -> None:
    reason = "Paused because of {n} — <external>"
    state = {"exists": True, "groups_done": 1009, "groups_total": 8080, "reason": reason}
    english = questions.progress_words(state)
    with using_catalog(load_catalog(language)):
        text = questions.progress_words(state)
        assert text != english and display_number(8080) in text
        assert display_number(1010) in questions.next_group_words(state)
        assert reason in questions.paused_sentence(state)


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_copy_evidence_is_display_only(qtbot: Any, factory: SessionFactory, language: str) -> None:
    from copy import deepcopy

    from tests.ui.test_v0864_duplicates_panes import _two_copies

    from beatneat.ui import duplicates_presenter as presentation
    from beatneat.ui.duplicates_workspace import GROUP_SORT_ROLE

    title = "Keep · your choice {n} <file>"
    item = _two_copies(4, title)
    item.update(kept_by="you", kept_because="You chose this copy.", ranking={"rules": ["external"]})
    item["members"][0].update(format="flac", lossless=True)
    original = deepcopy(item)
    before = presentation.group_view(item, format_duration=str)
    sort_data = presentation.group_table_cells(item)
    with using_catalog(load_catalog(language)):
        page = _page(qtbot, factory)
        page.set_groups([item], more=False)
        after = presentation.group_view(item, format_duration=str)
        assert after.title == title and after.proof != before.proof
        assert after.why != before.why
        assert after.copies[0].tag != before.copies[0].tag
        assert after.copies[0].decoded != before.copies[0].decoded
        assert after.copies[0].tags != before.copies[0].tags
        assert after.copies[0].file == before.copies[0].file
        page.comparison.show_group(after)
        assert not page.comparison.analyse_button.isHidden()
        assert any(
            action.objectName() == "duplicatesKeepRankedAction"
            for action in page.comparison.keep_menu.actions()
        )
        for index in (2, 3, 4, 5):
            assert page.group_model.item(0, index).data(GROUP_SORT_ROLE) == sort_data[index - 1]
        assert page.group_model.item(0, 4).text() == after.why
        assert "groups" not in presentation.summary_text([item, item])
        assert "video track" not in presentation.video_note_text(5, 1)
        assert "decoder" not in presentation.decoded_summary(
            {"quality": {"profile": {"decoded": {"decode_errors": 2}}}}
        )
        assert (
            presentation.removal_preview_refusal({"companion_refusal": "still {n}"}) == "still {n}"
        )
    assert item == original


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_patterns_and_steps_keep_identifiers_and_data(qtbot: Any, language: str) -> None:
    from dataclasses import asdict

    from PySide6.QtWidgets import QLabel

    from beatneat.application.duplicate_patterns import PATTERNS
    from beatneat.ui.duplicate_patterns_view import DuplicatePatternsView
    from beatneat.ui.duplicate_ranking_view import DuplicateRankingView

    rows = [dict(asdict(p), groups=2000, removable_groups=1000) for p in PATTERNS]
    custom = "label · Keep {n} <custom>"
    rows.append(dict(id="unknown", label=custom, rule=custom, groups=2, removable_groups=0))
    with using_catalog(load_catalog(language)):
        view = DuplicatePatternsView()
        qtbot.addWidget(view)
        view.set_counts(rows, "bitrate", pilot_count=300, stale=False)
        for i, p in enumerate(PATTERNS, 1):
            cell = view.rail.item(i)
            assert cell.data(Qt.ItemDataRole.UserRole) == p.id
            assert not cell.text().startswith(p.label + "   ")
            assert cell.toolTip() != p.rule
        assert view.rail.item(len(rows)).text().startswith(custom)
        assert view.remove.isEnabled()
        view.subset_buttons["lossless"].click()
        assert view.selected_filters() == ("", ("lossless",))
        assert not view.remove.isEnabled()
        assert "Clear all" not in view.remove.toolTip()
        ladder = DuplicateRankingView(ladder=True)
        qtbot.addWidget(ladder)
        stages = [
            {
                "id": "bitrate",
                "label": "Bit rate",
                "state": "decides",
                "values": ["320 kbps", "128 kbps"],
            },
            {"id": "novel", "label": custom, "state": "tie", "values": [custom, None]},
        ]
        ladder.set_ranking(
            (), [{"paths": ["C:/kept.mp3", "C:/copy.mp3"], "kept": "C:/kept.mp3", "steps": stages}]
        )
        labels = {label.text() for label in ladder.findChildren(QLabel)}
        assert custom in labels and "Bit rate" not in labels
        assert "Tie" not in labels and "Decides" not in labels


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_confirmation_retains_exact_rows_and_plex_steps(language: str) -> None:
    from copy import deepcopy

    from beatneat.ui.duplicates_controller import removal_confirmation

    keep = "C:/Library/Keep {album}.flac"
    removed = "C:/Library/Remove {n} <song>.mp3"
    document: dict[str, Any] = {
        "files_removed": 1,
        "groups": [{"remove_paths": [removed], "kept_by": "you"}],
        "removal_destinations": {removed: "managed_recovery"},
        "bytes_freed": 10800000,
        "refused": [{"refused": [{"code": "version_differs"}, {"code": "future_key"}]}],
        "recovery_capacity": {"allowed": True, "message": "external {note}"},
    }
    before = deepcopy(document)
    english = removal_confirmation(document)
    with using_catalog(load_catalog(language)):
        plain = removal_confirmation(document)
        assert plain.title != english.title and plain.confirm_label == plain.title
        assert plain.kind == english.kind == "remove"
        assert plain.rows[0].track == english.rows[0].track
        assert plain.rows[0].tooltip == removed and plain.rows[0].field != english.rows[0].field
        assert "external {note}" in plain.summary and "Nothing is deleted" not in plain.summary
        assert "future_key" in " ".join(plain.problems)
        assert "The titles" not in " ".join(plain.problems)
        assert plain.reversibility != english.reversibility
        assert not any("Plex" in step for step in plain.steps)
        assert document == before
        with_rating = removal_confirmation(
            dict(
                document,
                user_data_carries=[
                    {"target_path": keep, "plex": {"rating": {"before": 2, "after": 8}}}
                ],
            )
        )
        assert len(with_rating.steps) == len(plain.steps) + 1
        assert keep in with_rating.rows[-1].tooltip
        assert "Plex rating" not in with_rating.rows[-1].tooltip
        assert any("Plex" in step or language == "pseudo" for step in with_rating.steps)


def test_read_only_restore_errors_and_undo_go_through_the_dialog(
    qtbot: Any, factory: SessionFactory
) -> None:
    from beatneat.ui.duplicates_controller import DuplicatesController, DuplicatesHooks

    specs = []

    def unused(*args: object) -> None:
        pytest.fail("Unexpected operation")

    with using_catalog(load_catalog("de")):
        hooks = DuplicatesHooks(
            unused,
            lambda spec: bool(specs.append(spec)),
            unused,
            unused,
            unused,
            unused,
            str,
            lambda *_args, **_options: None,  # write_refusal (0.9.7: asks at a click)
        )
        page = _page(qtbot, factory)
        controller = DuplicatesController(page, hooks)
        try:
            assert "Compared" not in controller._compared_text()
            controller.restore("demo", ["C:/Music/Title {n}.mp3"])
            assert len(specs) == 1
            assert "Restore" not in specs[0].title
            assert specs[0].rows[0].track == "Title {n}.mp3"
            assert "Restore" not in specs[0].summary
            controller._cancel_missed()
            assert "already finished" not in page.status_label.text()
        finally:
            controller.shutdown()


def test_all_builtin_duplicate_refusals_have_receiver_local_text() -> None:
    from beatneat.automation.duplicate_copy_operations import REFUSAL_MESSAGES
    from beatneat.ui.duplicate_refusals import display_reasons

    assert dict(display_reasons) == REFUSAL_MESSAGES
    for lang in ("de", "fr", "es", "pseudo"):
        with using_catalog(load_catalog(lang)):
            for key, english in REFUSAL_MESSAGES.items():
                assert display_reasons[key] != english, key
            assert display_reasons.get("private", "private") == "private"


def test_pattern_job_displays_the_writer_and_leaves_custom_errors_alone(
    qtbot: Any, factory: SessionFactory
) -> None:
    from beatneat.ui.action_availability import WriterOffer, read_only_reason
    from beatneat.ui.duplicate_removal_job import DuplicateRemovalJob

    page = _page(qtbot, factory)
    failures: list[str] = []
    # This text was prepared on a worker without the UI's draft catalog.
    blocked = read_only_reason("remove copies", offer=WriterOffer.WINDOW)
    with using_catalog(load_catalog("es")):
        job = DuplicateRemovalJob(page, lambda: None, anchor=page.progress_bar, window=None)
        job.failed.connect(failures.append)
        try:
            job._failed("start", blocked)
            job._failed("resume_operation_run", "custom {text} — remove copies")
            assert failures[0] == read_only_reason("remove copies", offer=WriterOffer.WINDOW)
            assert failures[1] == "custom {text} — remove copies"
            assert job.job.label != "Removing duplicate copies"
        finally:
            job.shutdown()


@pytest.mark.parametrize("lang", ["de", "es", "fr", "pseudo"])
def test_swap_reasons_paths_and_empty_states_use_data_not_captions(
    qtbot: Any, factory: SessionFactory, lang: str
) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QWidget

    from beatneat.ui import duplicate_swaps_flow as flow
    from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog

    original = "C:/Albums/{n} & More/Approved.mp3"
    song = {
        "path": original,
        "restored": True,
        "original": True,
        "mirror_root": "X:/saved",
        "quality": "User bitrate",
        "repair": True,
    }
    proposal = {
        "state": "proposed",
        "key": "abc",
        "verdict": "swap",
        "keep": [song],
        "recycle": [{"path": "C:/old.mp3"}],
        "reason": "custom {reason}",
        "note": "Keep",
    }
    preview = {
        "items": [proposal],
        "files_restored": 1,
        "files_from_backup_originals": 1,
        "files_from_backup_copies": 1,
        "files_removed": 1,
        "files_repaired": 1,
    }
    english = flow.confirmation(preview, confirm_review=True)
    window = QWidget()
    qtbot.addWidget(window)
    window._session_factory = factory
    window._user_settings = SimpleNamespace(
        duplicate_reaudit_confirm_review=True, duplicate_copies_pattern_pilot_groups=1200
    )
    with using_catalog(load_catalog(lang)):
        dialog = DuplicateSwapsDialog(window, embedded=True)
        try:
            assert dialog.windowTitle() != "Past removals to review"
            assert dialog.filter.currentData() == ["proposed", "approved", "failed"]
            assert dialog.filter.currentText() != "All waiting"
            assert dialog.reason_filter.currentData() == ""
            assert dialog.table.horizontalHeaderItem(0).text() != "State"
            assert display_number(1200) in dialog.pilot.text()
            dialog.show_proposals([proposal])
            assert dialog.table.item(0, 0).text() != "Waiting for review"
            assert "Approved.mp3" in dialog.table.item(0, 2).text()
            assert dialog.table.item(0, 4).text() == "custom {reason}"
            assert original in dialog.table.item(0, 1).toolTip()
            dialog.table.selectRow(0)
            assert dialog.selected_proposals() == [proposal]
            assert "Swap " not in dialog.apply_button.text()
            dialog.show_proposals([])
            dialog.filter.blockSignals(True)
            dialog.filter.setCurrentIndex(2)
            assert dialog.filter.currentData() == ["approved"]
            empty = dialog._empty_text()
            assert "No approved swap" not in empty
            dialog.filter.setItemText(2, "Rejected")
            assert dialog._empty_text() == empty
            dialog.filter.setCurrentIndex(3)
            assert dialog._empty_text() != empty
            spec = flow.confirmation(preview, confirm_review=True)
            assert spec.title != english.title and spec.summary != english.summary
            assert spec.rows[0].tooltip == original and "User bitrate" in spec.rows[0].after
            assert spec.steps != english.steps and spec.reversibility != english.reversibility
            assert "restored" not in flow.execute_outcome(preview)
            assert flow.row_words({"state": "custom", "verdict": "unknown"})[:2] == (
                "custom",
                "unknown",
            )
        finally:
            dialog.shutdown()


@pytest.mark.parametrize("lang", ["es", "de", "fr", "pseudo"])
def test_album_history_and_playlist_maintenance_keep_the_reviewed_paths_and_id(
    qtbot: Any, lang: str
) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.duplicate_maintenance_dialog import DuplicateMaintenanceDialog
    from beatneat.ui.tool_adapters_duplicates import broken_albums_outcome, playlist_repair_preview

    preview = {
        "counts": {"stale_entries": 1200, "playlists": 1, "replace": 1},
        "items": [
            {
                "action": "replace",
                "playlist_title": "Road {n}",
                "position": 3,
                "removed_path": "C:/Music/Then.mp3",
                "target_path": "C:/Music/Now.mp3",
            }
        ],
        "policy": "lossless",
        "policy_label": "the best retained lossless copy (highest quality)",
        "confirmation_id": "same-plan",
        "effects": "Custom effect {fields}",
    }
    album = {
        "status": "broken",
        "album": "{album}",
        "album_artist": "One · Two",
        "folder": "D:/My music",
        "removals": [
            {
                "position": {"track": 3},
                "path": "C:/Music/Then.mp3",
                "operation_id": "old-id",
                "kept_path": "C:/Music/Now.mp3",
                "kept_kind": "loose",
                "kept_kind_label": "a loose copy (not in a whole album)",
            }
        ],
    }
    report = {"summary": {"albums_broken": 1, "removals_breaking": 2}, "items": [album]}

    class Service:
        def preview_duplicate_removal_playlist_repair(self) -> Any:
            return preview

        def audit_duplicate_album_breaks(self, *, limit: int) -> Any:
            return report

    class Window(QWidget):
        def _create_ui_automation_service(self) -> Service:
            return Service()

    window = Window()
    qtbot.addWidget(window)
    original = playlist_repair_preview(preview)
    with using_catalog(load_catalog(lang)):
        shown = playlist_repair_preview(preview)
        assert original.context == shown.context == {"confirmation_id": "same-plan"}
        assert shown.spec is not None and original.spec is not None
        assert shown.spec.title != original.spec.title
        assert "Custom effect {fields}" in shown.spec.summary
        assert display_number(1200) in shown.message
        assert shown.spec.rows[0].track == "Road {n}" and shown.spec.rows[0].after == "Now.mp3"
        assert "the best retained" not in shown.lines[0] and " (replace)" not in shown.lines[1]
        albums = broken_albums_outcome(report)
        assert "whole album" not in albums.message and "a loose copy" not in albums.lines[-1]
        assert "{album}" in albums.lines[1] and "C:/Music/Then.mp3" in albums.lines[-1]
        for repair in (True, False):
            dialog = DuplicateMaintenanceDialog(
                window, repair_playlists=repair, write_refusal=lambda *_a, **_k: "blocked"
            )
            qtbot.waitUntil(lambda d=dialog: bool(d.details.toPlainText()) and not d._runner.busy)
            assert dialog.windowTitle() not in {"Broken albums", "Repair playlists"}
            assert " details" not in dialog.details.accessibleName()
            if repair:
                assert dialog._preview is not None and dialog._preview[1] == "same-plan"
                dialog._confirm_repair()
                assert dialog.status.text() == "blocked"
            else:
                assert "listed in Results" not in dialog.status.text()
                assert dialog.status.text() != albums.message
            dialog.reject()


def test_large_group_uses_numeric_sort_values_and_the_same_english_title_key(
    qtbot: Any, factory: SessionFactory
) -> None:
    from beatneat.ui.duplicates_presenter import group_table_cells, list_entry
    from beatneat.ui.duplicates_workspace import GROUP_SORT_ROLE

    group = {"group_id": "untitled", "members": [{}] * 1200}
    en_title = list_entry(group)[0]
    assert group_table_cells(group)[0] == "1200"
    assert "1200 copies" in list_entry(group)[1]
    with using_catalog(load_catalog("de")):
        page = _page(qtbot, factory)
        page.set_groups([group], more=False)
        assert page.group_model.item(0, 1).text() == display_number(1200)
        assert page.group_model.item(0, 1).data(GROUP_SORT_ROLE) == 1200
        assert page.group_model.item(0, 0).data(GROUP_SORT_ROLE) == en_title
        assert page.group_model.item(0, 0).text() != en_title


@pytest.mark.parametrize("lang", ["de", "fr", "es", "pseudo"])
def test_detailed_audio_and_album_reasons_preserve_supplied_data(lang: str) -> None:
    from copy import deepcopy

    from beatneat.ui.duplicates_presenter import group_view, ranking_reason

    reason = "the kept copy has a higher effective bit rate (320 kbps; this copy: 180 kbps)"
    other = "D:/Folder/Keep {n}.mp3"
    data = {
        "kept_path": "E:/One/Name.mp3",
        "members": [
            {
                "rank": 2,
                "kept": False,
                "path": other,
                "quality_reason": reason,
                "deciding_stage": "bitrate.lossy",
                "quality": {"summary": "MP3 180 kbps, 44.1 kHz, DR 9, -15.3 LUFS"},
            },
            {
                "rank": 1,
                "kept": True,
                "path": "E:/One/Name.mp3",
                "quality": {"summary": "MP3 320 kbps, 44.1 kHz"},
            },
        ],
        "kept_because": f"Kept MP3 320 kbps, 44.1 kHz; removed MP3 180 kbps, 44.1 kHz: {reason}.",
    }
    before = deepcopy(data)
    assert ranking_reason(data) == data["kept_because"]
    unit = {
        "unit_id": "a",
        "album": "{n} & Live",
        "album_artist": "One",
        "folder": "E:/One",
        "track_count": 12,
        "decision": "kept_only",
    }
    unit["because"] = 'The whole album "{n} & Live" (One, 12 tracks) in E:/One is kept whole.'
    album = {
        "album_rule": "whole_album",
        "album_units": [unit],
        "kept_because": unit["because"]
        + " The loose copies that rank below the kept copy can be removed.",
    }
    chosen = {
        "kept_by": "you",
        "kept_because": "You chose this copy; Keep {n}.mp3 is kept as the best MP3 copy.",
        "members": [{"kept": True, "path": other}],
    }
    with using_catalog(load_catalog(lang)):
        view = group_view(data, format_duration=str)
        assert "Kept MP3" not in view.why and "the kept copy" not in view.copies[1].reason
        assert "320 kbps" in view.why and "180 kbps" in view.copies[1].reason
        assert data == before
        assert "Keep {n}.mp3" in ranking_reason(chosen) and "best MP3" not in ranking_reason(chosen)
        assert "{n} & Live" in ranking_reason(album) and "E:/One" in ranking_reason(album)
        assert "whole album" not in ranking_reason(album) and "loose copies" not in ranking_reason(
            album
        )
        supplied = "Kept MP3 320 kbps; removed untouched personal decision {n}."
        assert ranking_reason(dict(data, kept_because=supplied)) == supplied
        unknown = "You chose this copy; custom text and {file}.mp3"
        assert ranking_reason(dict(chosen, kept_because=unknown)) == unknown


def test_duplicate_reasons_only_substitute_known_measurements_and_albums() -> None:
    from beatneat.ui.duplicate_explanations import audio_text, loss_reason
    from beatneat.ui.duplicates_presenter import ranking_reason

    audio = "a 16.0 kHz cutoff (upconverted, about 128 kbps of audio), 2 decoder error(s)"
    early = "ends at about 7.9 kHz (an old recording or a converted MP3), 2 decoder error(s)"
    unit = {
        "unit_id": "a",
        "album": "A",
        "album_artist": "B",
        "folder": "X:/A",
        "track_count": 3,
        "decision": "kept_best",
        "albums_in_cluster": 2,
        "decided_by": "format_class",
        "detail": {"format_class": "lossless"},
    }
    intro = (
        'The whole album "A" (B, 3 tracks) in X:/A is the best lossless album '
        "of 2 whole copies of the album. "
    )
    entry = {
        "kept_because": intro
        + "Your Duplicate copies: formats setting keeps the best album of each format class whole.",
        "album_units": [unit],
    }
    before = ranking_reason(entry)
    with using_catalog(load_catalog("de")):
        assert "16,0 kHz" in audio_text(audio) and "128" in audio_text(audio)
        assert "decoder" not in audio_text(audio)
        assert "7,9 kHz" in audio_text(early) and "decoder" not in audio_text(early)
        assert audio_text("unfamiliar {n}, metadata") == "unfamiliar {n}, metadata"
        assert loss_reason({"quality_reason": "custom {n}"}) == "custom {n}"
        result = ranking_reason(entry)
        assert "X:/A" in result and "best lossless" not in result and result != before
        assert (
            ranking_reason(dict(entry, kept_because=before + " My note.")) == before + " My note."
        )
