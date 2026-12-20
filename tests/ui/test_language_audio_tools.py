"""Audio Tools may translate their display, never an operation, path or recorded tag."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from beatneat.domain.loudness import TRACK_GAIN
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.loudness_dialog import LoudnessDialog


@pytest.mark.parametrize(
    ("language", "title", "gain", "backup"),
    [
        ("en", "Loudness tags", "Track gain", "verified backup"),
        ("de", "Lautstärke-Tags", "Titelverstärkung", "geprüfte Sicherung"),
        ("fr", "Tags de volume", "Gain du morceau", "sauvegarde vérifiée"),
        ("es", "Etiquetas de volumen", "Ganancia de la pista", "copia de seguridad verificada"),
        ("pseudo", "", "", ""),
    ],
)
def test_loudness_displays_the_exact_preview_before_a_write(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    title: str,
    gain: str,
    backup: str,
) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    track = Path("Warning {n}.flac")
    asks, submitted = [], []

    def answer(*args: Any) -> QMessageBox.StandardButton:
        asks.append(args)
        return QMessageBox.StandardButton.No if len(asks) == 1 else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    with using_catalog(load_catalog(language)):
        dialog = LoudnessDialog(owner, lambda: None, lambda: None)
        monkeypatch.setattr(dialog, "_submit", lambda *args, **kw: submitted.append(args))
        dialog.set_scope([track])
        assert dialog.accessibleName() == dialog.windowTitle()
        if title:
            assert dialog.windowTitle() == title
        if language != "en":
            assert dialog.windowTitle() != "Loudness tags"
            assert dialog.table.horizontalHeaderItem(0).text() != "File"
            assert dialog.audit_button.accessibleName() != "Audit tags"
            assert "Library files" not in dialog.status.text()
        audit = {
            "items": [{"path": str(track), "findings": ["Missing track gain or peak", "custom"]}]
        }
        dialog._show_result("library.loudness_tags.audit", audit)
        assert dialog.table.item(1, 1).text() == "custom"
        if language != "en":
            assert dialog.table.item(0, 1).text() != "Missing track gain or peak"
        preview = {
            "items": [{"path": str(track), "after": {TRACK_GAIN: "-1.20 dB"}, "before": {}}],
            "confirmation_id": "exact",
            "executable": True,
        }
        dialog._show_result("library.loudness_tags.preview", preview)
        assert dialog.table.item(0, 0).text() == track.name
        assert dialog.table.item(0, 3).text() == "-1.20 dB"
        if gain:
            assert dialog.table.item(0, 1).text() == gain
        dialog._write()
        assert not submitted
        assert asks[-1][-1] == QMessageBox.StandardButton.No
        assert backup in asks[-1][2]
        if language == "en":
            assert asks[-1][2] == (
                "Write the displayed tag changes for 1 files? "
                "A verified backup is kept for each file."
            )
        dialog._write()
        assert submitted == [
            ("library.loudness_tags.execute", {"paths": [str(track)], "confirmation_id": "exact"})
        ]


def test_audio_progress_uses_home_counts_without_changing_the_english_line() -> None:
    from beatneat.ui.loudness_dialog import run_line

    assert run_line(12, 100, unit="files") == "12 of 100 files done · 12% · Estimating…"
    with using_catalog(load_catalog("de")):
        assert "Dateien" in run_line(12, 100, unit="files")
        assert "tracks" not in run_line(25, 180, unit="tracks", eta_seconds=82)
        assert "songs" not in run_line(12, 100, unit="songs")
        assert "Estimating" not in run_line(12, 100, unit="files")
        assert run_line(None, None, unit="tracks") == ""
        assert run_line(12, None, unit="tracks", running=False) == ""


def test_leveling_localizes_the_worker_preview_but_sends_the_same_request(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from tests.ui.test_audio_leveling_page import _Service, expected_request

    from beatneat.ui import audio_leveling_page as leveling

    service = _Service(tmp_path / "One.mp3")
    confirmations = []
    layouts = {}

    def remember(_table: Any, _factory: Any, key: str, **options: Any) -> None:
        layouts[key] = options.get("column_ids")

    monkeypatch.setattr(leveling, "remember_table_layout", remember)
    with using_catalog(load_catalog("de")):
        page = leveling.AudioLevelingPage(
            lambda: service, confirm=lambda _page, spec: confirmations.append(spec) or False
        )
        qtbot.addWidget(page)
        try:
            page.open_selection(
                (service.source,), SimpleNamespace(default_library_location=""), audit_on_open=True
            )
            page.show()
            qtbot.waitUntil(lambda: page.next_button.isEnabled() and page._potential == 2)
            assert page.method.currentText() == "Nur Tags"
            assert page.method.currentData() == "tags"
            assert layouts["audio-leveling-receipts"] == ("Track", "Result", "Details")
            assert service.calls == [
                ("library.leveling.plan", {"request": expected_request(service.source)})
            ]
            page.next_button.click()
            qtbot.waitUntil(lambda: page._run.get("status") == "completed")
            page.next_button.click()
            qtbot.waitUntil(page.write_button.isEnabled)
            model = page.preview_table.model()
            assert model.headerData(0, Qt.Orientation.Horizontal) == "Titel"
            assert model.index(0, 1).data() == "+2,10 dB"
            assert model.index(0, 5).data() == "Bereit"
            page.write_button.click()
            assert confirmations[0].rows[0].after == "+2,10 dB"
            assert confirmations[0].rows[0].track == service.source.name
            assert not any(call[0].endswith(".execute") for call in service.calls)
        finally:
            page.shutdown()


@pytest.mark.parametrize("replace", [False, True])
def test_conversions_use_the_reviewed_location_even_when_the_labels_collide(
    qtbot: QtBot, replace: bool
) -> None:
    from beatneat.ui.format_conversion_page import FormatConversionPage, _preview_row

    confirmations = []
    with using_catalog(load_catalog("fr")):
        page = FormatConversionPage(
            lambda: None, confirm=lambda _, spec: confirmations.append(spec) or False
        )
        qtbot.addWidget(page)
        try:
            assert page.location.itemText(0) == "À côté de l\u2019original"
            for index in range(page.location.count()):
                page.location.setItemText(index, "Exemple")
            page.location.setCurrentIndex(page.location.findData("beside"))
            source, target = "Disque/{album}.wav", "Disque/{album}.flac"
            item = {
                "source": source,
                "target": target,
                "status": "ready",
                "retire_source": replace,
                "sidecars": ["Info.txt"],
                "notice": "Keep {album}",
            }
            page._preview = {
                "confirmation_id": "a" * 64,
                "location": "replace" if replace else "beside",
                "items": [item],
            }
            page._write()
            (spec,) = confirmations
            assert "1 morceau" in spec.summary
            assert ("dossier de récupération" in spec.summary) == replace
            assert spec.rows[0].before == (source if replace else None)
            assert spec.rows[0].after == target
            if not replace:
                assert source in spec.rows[0].tooltip
            note = _preview_row(item, ("Cover.jpg",))[-1]
            assert "Keep {album}" in note and "Info.txt" in note and "Cover.jpg" in note
            assert "Copies " not in note and "Leaves these files" not in note
        finally:
            page.shutdown()


def test_measurements_display_local_numbers_but_keep_tag_values_and_row_paths(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import tempo_key_page as tempo

    monkeypatch.setattr(tempo, "addon_available", lambda _: True)
    with using_catalog(load_catalog("es")):
        page = tempo.TempoKeyPage(lambda: None)
        qtbot.addWidget(page)
        try:
            assert page.heading.text() == "BPM y tonalidad"
            item = {
                "path": "BPM {n}.mp3",
                "status": "measured",
                "bpm": 128.5,
                "bpm_agreements": 2,
                "windows_read": 3,
                "retained_initial_key": "Fm",
                "tag_comparison": {
                    "measurement_revision": "key",
                    "proposed": {"bpm": "128.5"},
                },
            }
            page._show_results({"total": 1, "items": [item], "suggestion_count": 1})
            assert page.results.item(0, 1).text() == "128,5 (2 de 3)"
            assert "sin confirmar" in page.results.item(0, 2).text()
            assert "anterior" in page.results.item(0, 2).toolTip()
            page.results.selectRow(0)
            assert page._results["items"][0] == item
            (row,) = tempo._change_rows(
                {"path": item["path"], "current": {}, "proposed": {"bpm": "128.5"}}
            )
            assert row.after == "128.5" and row.track == item["path"]
        finally:
            page.shutdown()


def test_mood_help_keeps_external_evaluation_text_and_missing_addon_guards(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import tempo_key_page as tempo

    monkeypatch.setattr(tempo, "mood_addon_available", lambda: False)
    with using_catalog(load_catalog("de")):
        page = tempo.TempoKeyPage(lambda: None, mood=True)
        qtbot.addWidget(page)
        try:
            assert not page.count_button.isEnabled()
            assert "Mood analysis" not in page.status.text()
            text = tempo._evaluation_text(
                {
                    "summary": "Custom {n} evidence",
                    "accuracy": 0.825,
                    "correct": 33,
                    "accepted": 40,
                    "coverage": 0.4,
                    "held_out": 100,
                }
            )
            assert text.startswith("Custom {n} evidence\n")
            assert "82,5" in text and "40,0" in text and "DEAM" in text
        finally:
            page.shutdown()


def test_trim_edges_have_local_spoken_controls_and_stable_positions(
    qtbot: QtBot, tmp_path: Path
) -> None:
    from tests.ui.test_audio_trim_page import _finding

    from beatneat.ui.audio_trim_detail import TrimDetail, removed_words
    from beatneat.ui.trim_waveform import clock

    item = _finding(1, tmp_path, start=12.5, end=0, start_reason="previous_song")
    with using_catalog(load_catalog("de")):
        detail = TrimDetail()
        qtbot.addWidget(detail)
        edge = detail.edges["start"]
        edge.show_edge(item, 12.5, adjusted=True)
        assert edge.hear_kept.property("actionIcon") == "play"
        assert edge.hear_removed.property("actionIcon") == "play"
        assert "Anfang" in edge.hear_kept.accessibleName()
        assert "Anfang" in edge.waveform.accessibleName()
        assert "12,5" in edge.heading.text()
        assert "vielleicht" in removed_words(item, "start", 12.5)
        assert clock(72.25) == "1:12,25"
        assert item["request"]["keep_from"] == 551250


def test_trim_filter_count_refresh_and_exact_confirmation_use_original_song(
    qtbot: QtBot, tmp_path: Path
) -> None:
    from tests.ui.test_audio_trim_page import _finding, _Service, _Trimmer

    from beatneat.ui.audio_trim_page import AudioTrimPage

    song = _finding(4, tmp_path, end=12.5, confidence="check")
    service = _Service([song])
    trimmer = _Trimmer(service)
    confirmations = []
    with using_catalog(load_catalog("es")):
        page = AudioTrimPage(
            lambda: service, confirm=lambda _page, spec: confirmations.append(spec) or False
        )
        qtbot.addWidget(page)
        try:
            index = page.reason.findData("silence")
            assert page.reason.itemText(index) == "Silencio"
            page.reason.setItemText(index, "Otra (1)")
            page._show_counts({"reasons": {"silence": 4}, "confidences": {"check": 1}})
            assert page.reason.itemText(index) == "Silencio (4)"
            assert page.reason.itemData(index) == "silence"
            page._rows.replace([song])
            assert page._rows.text_for_paint(0, 4) == "Compruébalo"
            preview = trimmer.preview([song["request"]])
            page._ask({**preview, "songs": [song]})
            (spec,) = confirmations
            assert "1 canción" in spec.title and "12,5" in spec.summary
            assert spec.rows[0].before == "2:00,0"
            assert spec.rows[1].field == "Final"
            assert spec.rows[1].tooltip == song["path"]
            assert not trimmer.trims
        finally:
            page.shutdown()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_repair_confirmations_keep_the_plan_and_unknown_refusals_intact(language: str) -> None:
    from beatneat.ui import lossless_repair_flow as repairs

    ready = {
        "status": "ready",
        "path": "User/{n}.mp3",
        "plan": {
            "action": "replaced",
            "manual_repair": "replace_vbri",
            "tlen_before_ms": 3000,
            "tlen_after_ms": 28682,
            "header": "Xing",
        },
    }
    refused = {"status": "blocked", "path": "User/Test.mp3", "reason": "Unknown {n}"}
    with using_catalog(load_catalog(language)):
        spec = repairs.confirmation("duration_header", {"items": [ready, refused]})
        assert "Repair 1 duration header" not in spec.title
        assert spec.problems == ("Test.mp3: Unknown {n}",)
        assert "Only the listed" not in spec.summary
        if language != "pseudo":
            assert "TLEN" in spec.summary
        assert "Xing" in spec.plain_text()
        assert spec.rows[0].track == "{n}.mp3"
        assert spec.rows[0].tooltip.startswith("User/{n}.mp3")
        if language == "de":
            assert spec.rows[0].after == "28.682 ms"
        assert "unchanged" not in repairs.outcome_text(
            "duration_header", {"repaired_count": 1, "failed_count": 1}
        )
        assert ready["plan"]["tlen_after_ms"] == 28682


def test_truncated_frame_still_requires_exact_selection_and_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from beatneat.ui import audio_tools_controller as controller

    path = Path("Artist {name}.mp3")
    preview = {
        "repairable_count": 1,
        "backup_strategy": "full_file",
        "items": [{"path": str(path), "repairable": True}],
    }
    notices, prompts = [], []
    window = SimpleNamespace(_show_audio_integrity_status=notices.append)
    stub = SimpleNamespace(_window=window, _window_closed=lambda: False)
    monkeypatch.setattr(controller, "confirm_write", lambda _, spec: prompts.append(spec) or False)
    with using_catalog(load_catalog("fr")):
        for selected in ((Path("Other.mp3"),), (path,)):
            prepared = controller._RepairPreview(None, None, selected, preview)
            controller.AudioToolsController._confirm_frame_repair(stub, prepared)
        assert len(notices) == 2 and "aperçu" in notices[0]
        (spec,) = prompts
        assert "1 fichier" in spec.title and "26" in spec.summary
        assert "sauvegarde" in spec.reversibility
        assert spec.rows[0].tooltip == str(path)
        assert "annulée" in notices[1]


def test_repair_activity_jobs_keep_the_same_label_for_completion(qtbot: QtBot) -> None:
    from beatneat.ui.activity_jobs import job_name
    from beatneat.ui.audio_tools_controller import AudioToolsController

    window = QWidget()
    qtbot.addWidget(window)
    with using_catalog(load_catalog("fr")):
        controller = AudioToolsController(window)
        frame, repair = controller.frame_repair_job, controller.lossless_repair_job
        assert (frame.label, repair.label) == ("Repairing final frames", "Repairing audio")
        assert job_name(frame.label) == "Réparation des dernières trames"
        assert job_name(repair.label) == "Réparation du son"
        assert frame.controls.writes_files and repair.controls.writes_files
        assert "suspendue" in frame.controls.pause_note
    assert job_name(frame.label) == frame.label
