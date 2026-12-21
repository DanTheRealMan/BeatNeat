"""The new folder labels keep template syntax and release type names in every language."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QFormLayout, QWidget
from pytestqt.qtbot import QtBot

from beatneat.application.album_name_parts import AlbumYear
from beatneat.config import UserSettings
from beatneat.domain.naming import NamingError, validate_naming_template
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.album_notes import year_document_note, year_note
from beatneat.ui.naming_errors import naming_error_text
from beatneat.ui.path_naming_settings import PathNamingSettingsGroup


@pytest.mark.parametrize(
    ("language", "label", "missing"),
    [
        ("en", "Release type", "Without release details"),
        ("de", "Veröffentlichungsart", "Ohne Angaben zur Veröffentlichung"),
        ("fr", "Type de parution", "Sans détails sur la parution"),
        ("es", "Tipo de lanzamiento", "Sin datos del lanzamiento"),
    ],
)
def test_settings_examples_and_parts(qtbot: QtBot, language: str, label: str, missing: str) -> None:
    with using_catalog(load_catalog(language)):
        page = QWidget()
        qtbot.addWidget(page)
        group = PathNamingSettingsGroup(UserSettings(), parent=page)
        group.add_rows(QFormLayout(page))
        combo = group.naming_preset_setting
        combo.setCurrentIndex(combo.findData("custom"))
        edit = group.naming_template_setting
        edit.setText("{album_artist}/{album}< ({edition})>< [{release_type}]>/{title}.mp3")
        assert group.parts_picker.buttons["release_type"].text() == label
        with_details, without = group.naming_pattern_preview.text().splitlines()
        assert r"Example Album (2012 remaster) [Live]\Example Song.mp3" in with_details
        assert without.startswith(missing)
        assert r"Example Album\Example Song.mp3" in without
        assert group.values()["naming_template"] == edit.text()
        for field in ("{release_type}", "{edition}"):
            text = "{album}/<" + field + "> {title}.mp3"
            edit.setText(text)
            with pytest.raises(NamingError) as caught:
                validate_naming_template(text)
            reason = naming_error_text(str(caught.value))
            assert reason.count(field) == 1
            if language != "en":
                assert reason != str(caught.value)


@pytest.mark.parametrize("language", ["de", "fr", "es"])
@pytest.mark.parametrize(
    "note",
    [
        "too_long",
        "disputed",
        "path_limit",
    ],
)
def test_both_previews_translate_known_reasons_and_preserve_new_server_text(
    language: str, note: str
) -> None:
    value = AlbumYear("North Pier", None, release_note=note)
    with using_catalog(load_catalog(language)):
        translated = year_note(value)
        assert translated != value.message and "North Pier" in translated
        assert year_document_note(value.document()) == translated
        if note == "too_long":
            assert "40" in translated
        changed = {**value.document(), "message": "Another case"}
        assert year_document_note(changed) == "Another case"
        assert year_document_note({**changed, "release_note": []}) == "Another case"


@pytest.mark.parametrize("failed", [False, True])
def test_review_asks_about_the_shown_release_off_the_window_thread(
    qtbot, monkeypatch, tmp_path, failed
):
    from dataclasses import replace
    from threading import Event, get_ident
    from unittest.mock import Mock

    from PySide6.QtWidgets import QLabel

    from beatneat.domain.naming_parts import AlbumParts
    from beatneat.ui import review_fields_controller as fields

    window = QWidget()
    qtbot.addWidget(window)
    window._defer_startup_work = True
    window._user_settings = UserSettings(
        naming_template="{album_artist}/{album}< ({edition})>/{title}.mp3",
        path_update_mode="standardized",
    )
    window._session_factory = Mock()
    window.review_page = page = Mock()
    window.review_selection = selection = Mock()
    window.review_selection_controller = Mock()
    page.lock_filename_field_checkbox.isChecked.return_value = False
    page.target_path_preview_value = QLabel(window)
    page.review_path_value = QLabel(window)
    source = tmp_path / "Incoming" / "Song.mp3"
    item = Mock(path=str(source), review_state="required")
    candidate = Mock(id="earlier")
    selection.render_epoch = 1
    selection.candidate_id = candidate.id
    selection.review_path = source
    selection.artwork_candidate = None
    selection.candidate_has_metadata_changes = False
    controller = fields.ReviewFieldsController(window)
    controller.effective_review_values = Mock(
        return_value=("Song", "The Alders", "Coastlines", "The Alders", "1969")
    )
    controller.effective_positions = Mock(return_value=(1, None, None, None))
    controller.set_comparison_pair_changed = Mock()
    controller.sync_review_row_state = Mock()
    controller.render_proposal_summary = Mock()
    gui = get_ident()
    started, resume = Event(), Event()
    reads = []

    def read(_factory, song, **kwargs):
        key = kwargs.get("proposed_candidate_id")
        reads.append((get_ident(), key))
        started.set()
        if get_ident() != gui:
            assert resume.wait(5)
        if failed:
            raise OSError("comparison unavailable")
        return replace(song.metadata, album_parts=AlbumParts(edition=key))

    monkeypatch.setattr(fields, "with_album_parts", read)
    try:
        controller.refresh_target_path_preview(item, candidate, roots=(tmp_path,))
        qtbot.waitUntil(started.is_set)
        assert reads[0][0] != gui
        assert controller.waiting_for_folder()
        assert not controller.nothing_is_proposed(item, candidate)
        selection.candidate_id = "newer"
        selection.render_epoch += 1
        assert not controller.waiting_for_folder()
        controller.refresh_target_path_preview(item, Mock(id="newer"), roots=(tmp_path,))
        resume.set()
        if failed:
            qtbot.waitUntil(
                lambda: (
                    page.target_path_preview_value.text() == fields.review_text.QUEUE_LOAD_FAILED()
                )
            )
            assert not controller.nothing_is_proposed(item, candidate)
            controller.sync_review_row_state.assert_not_called()
            return
        qtbot.waitUntil(lambda: "Coastlines (newer)" in page.review_path_value.text())
        assert not controller.waiting_for_folder()
        assert [key for _, key in reads] == ["earlier", "newer"]
        controller.sync_review_row_state.assert_called_once_with(item)
    finally:
        resume.set()
        controller.shutdown()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_full_auto_activity_reports_each_shared_album_once(qtbot: QtBot, language: str):
    from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    albums = [AlbumYear(name, None, release_note="disputed") for name in ("Coastlines", "Harbour")]
    with using_catalog(load_catalog(language)):
        panel.set_finished({"album_years": [album.document() for album in albums]})
        feed = panel.activity_feed
        lines = [feed.item(i).text() for i in range(feed.count())]
        for album in albums:
            assert lines.count(" ".join(year_note(album).split())) == 1


def test_full_auto_activity_explains_a_deferred_rename_and_a_neighbouring_cover(qtbot: QtBot):
    from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    album = AlbumYear("Coastlines", "1969", deferred_folder="Coastlines (1969)")
    warning = "cover.jpg in Piers may belong to Coastlines, whose songs are still there."
    panel.set_finished({"album_years": [album.document()], "folder_image_notes": [warning]})
    feed = panel.activity_feed
    lines = [feed.item(i).text() for i in range(feed.count())]
    assert lines.count(album.message) == 1
    assert lines.count(warning) == 1


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_full_auto_activity_keeps_the_servers_album_decisions(qtbot: QtBot, language: str):
    from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    messages = {
        "unresolved": "1 song of Coastlines is unresolved, so the album stays in its folder.",
        "settled": "Rename would move Coastlines to Coastlines (1969).",
        "minority": "Research for this song names another release than the rest of Coastlines.",
        "tie": "Check the release of Coastlines in Review.",
        "split": "Coastlines already has two folders.",
    }
    ordinary = AlbumYear("North Pier", "2004", 3, 4)
    notes = [
        {"album": "Coastlines", "folder_notice": kind, "message": message}
        for kind, message in messages.items()
    ]
    with using_catalog(load_catalog(language)):
        panel.set_finished({"album_years": [ordinary.document(), *notes]})
        feed = panel.activity_feed
        lines = [feed.item(i).text() for i in range(feed.count())]
        assert lines[-len(notes) :] == list(messages.values())
        assert year_note(ordinary) not in lines
        # Extra year fields must not turn a server notice into a localized year summary.
        assert (
            year_document_note({**ordinary.document(), "folder_notice": "split"})
            == ordinary.message
        )


@pytest.mark.parametrize("blocked", [False, True])
def test_full_auto_path_preview_preserves_the_shared_folder_note(
    qtbot: QtBot, tmp_path, monkeypatch, blocked: bool
):
    from types import SimpleNamespace

    from beatneat.ui import full_auto_controller
    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    path = tmp_path / "Incoming" / "one.mp3"
    album = AlbumYear("Coastlines", None, release_note="disputed")
    notice = {
        "album": "North Pier",
        "folder_notice": "settled",
        "message": "Rename would move North Pier to North Pier (1987).",
    }
    authority = {
        "album_years": [album.document(), notice],
        "companion_moves": [
            {
                "path": str(path),
                "target_path": str(tmp_path / "Album" / "one.mp3"),
                "retains_album_companions": True,
                "companions": [],
            }
        ],
    }
    if blocked:
        reason = "A folder companion destination already exists: cover"
        authority = {"folder_image_holds": [{"path": str(path), "reason": reason}]}
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {"confirmation_id": "exact", "preview": authority}
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = full_auto_controller.FullAutoController(window)
    worker = FullAutoWorker(service, (path,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    seen = []

    def decline(_parent, spec):
        seen.extend(spec.problems)
        return False

    monkeypatch.setattr(full_auto_controller, "confirm_write", decline)
    with using_catalog(load_catalog("fr")):
        worker.run()
        assert seen == (
            [f"one.mp3: {reason}"] if blocked else [year_note(album), notice["message"]]
        )
