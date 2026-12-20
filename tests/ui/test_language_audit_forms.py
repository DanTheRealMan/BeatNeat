"""Audio checks display drafts without changing command, record or column identities."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import decode_verify_dialog as decode
from beatneat.ui import integrity_recheck_dialog as integrity


@pytest.mark.parametrize(
    ("language", "title", "start", "file", "damaged"),
    [
        ("de", "Vollständig dekodieren", "Prüfen", "Datei", "Beschädigt"),
        ("fr", "Décodage complet", "Vérifier", "Fichier", "Endommagé"),
        ("es", "Decodificación completa", "Verificar", "Archivo", "Dañado"),
    ],
)
def test_decode_choices_and_selected_records_keep_their_keys(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    title: str,
    start: str,
    file: str,
    damaged: str,
) -> None:
    layouts: dict[str, tuple[str, ...]] = {}

    def remember(table: Any, factory: Any, key: str, *, column_ids: tuple[str, ...] = ()) -> None:
        layouts[key] = column_ids

    monkeypatch.setattr(decode, "remember_table_layout", remember)
    with using_catalog(load_catalog(language)):
        owner = QWidget()
        qtbot.addWidget(owner)
        dialog = decode.DecodeVerifyDialog(owner)
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() == dialog.accessibleName() == title
        assert dialog.start_button.text() == dialog.start_button.accessibleName() == start
        assert dialog.findChild(QLabel, "decodeVerifyIntro").text() != decode.INTRO
        assert layouts["decode-verification-findings"] == decode.HEADERS
        assert dialog.table.horizontalHeaderItem(0).text() == file
        for index, (english, mode) in enumerate(decode.MODES):
            dialog.mode.setCurrentIndex(index)
            assert dialog.mode.currentText() != english
            assert dialog.mode.currentData() == mode
            assert dialog.since.isHidden() == (mode != "not_verified_since")
            assert dialog.workers.isHidden() == (mode != "stream_only")
        path = "Bär & Élise {n}.flac"
        detail = "MD5 {title} & <fingerprint>"
        first = {"path": path, "status": "damaged", "findings": [{"text": detail}]}
        dialog.show_items(
            [
                first,
                {
                    "path": "test.mp3",
                    "status": "attention",
                    "findings": [{"code": decode.GLITCH_CODE}],
                },
                {"path": "test.wav", "status": "future-code", "header_recheck": True},
            ]
        )
        dialog.table.selectRow(0)
        assert dialog.table.item(0, 0).text() == path
        assert dialog.table.item(0, 1).text() == damaged
        assert dialog.table.item(0, 2).text() == detail
        assert dialog.replace_button.isEnabled()
        assert dialog.selected_items()[0] is first
        assert first["status"] == "damaged"
        dialog.table.selectRow(1)
        assert dialog.table.item(1, 1).text() != "Plays with glitches"
        assert not dialog.replace_button.isEnabled()
        assert dialog.table.item(2, 1).text().startswith("future-code ")
        assert "header recheck" not in dialog.table.item(2, 1).text()
        dialog.shutdown()


@pytest.mark.parametrize(
    ("language", "title", "start", "end"),
    [
        ("de", "Dateien erneut prüfen", "Erneut prüfen", "Keine Datei wurde geändert."),
        ("fr", "Revérifier les fichiers", "Revérifier", "Aucun fichier modifié."),
        (
            "es",
            "Volver a comprobar archivos",
            "Comprobar de nuevo",
            "No se modificó ningún archivo.",
        ),
    ],
)
def test_integrity_choices_counts_and_outcomes(
    qtbot: Any,
    language: str,
    title: str,
    start: str,
    end: str,
) -> None:
    with using_catalog(load_catalog(language)):
        dialog = integrity.IntegrityRecheckDialog(lambda: pytest.fail("No service needed"))
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() == title
        assert dialog.start_button.text() == start
        assert dialog.cancel_button.accessibleName() != "Cancel: checking files again"
        assert (
            dialog.findChild(QLabel, "integrityRecheckWhatLabel").text()
            != integrity.WHAT_IS_CHECKED
        )
        assert dialog._job.job.label == integrity.JOB_LABEL == "Checking files again"
        dialog._on_count("count", 13245)
        assert display_number(13245) in dialog.count_label.text()
        assert "older version" not in dialog.count_label.text()
        assert integrity.result_text({}).endswith(end)
        assert "older version" not in integrity.count_text(1)
        result = integrity.result_text(
            {
                "selected": 12,
                "by_outcome": {
                    "pass": 3,
                    "fail": 2,
                    "attention": 1,
                    "changed_since_scan": 4,
                    "unreachable": 2,
                },
            }
        )
        assert all(str(n) in result for n in (6, 4, 2))
        assert result.endswith(end)
        dialog._on_count_failed("count", "diagnostic {file}")
        assert dialog.count_label.text().endswith("diagnostic {file}")
        dialog.shutdown()


@pytest.mark.parametrize(
    ("language", "end"),
    [
        ("de", "Keine Datei wurde geändert."),
        ("fr", "Aucun fichier modifié."),
        ("es", "No se modificó ningún archivo."),
    ],
)
def test_decode_results_report_the_original_counts(language: str, end: str) -> None:
    with using_catalog(load_catalog(language)):
        summary = decode.summary_text(
            {
                "in_scope": 12345,
                "verified_current": 10001,
                "damaged": 40,
                "undecodable": 8,
                "glitches": 1,
                "glitch_check": {"checked": 210, "mp3": 2001},
            }
        )
        assert all(display_number(n) in summary for n in (12345, 10001, 32, 8, 1, 210, 2001))
        assert "Verified" not in summary and "checked for glitches" not in summary
        combined = {
            "selected": 10,
            "stored": 8,
            "not_fully_checked": 2,
            "by_status": {"undecodable": 1, "damaged": 3, "needs_scan": 1, "superseded": 1},
            "scan_error_note": "detail {count}",
        }
        result = decode.result_text(combined)
        assert "5" in result and "detail {count}" in result
        assert "Verified" not in result and "not saved" not in result
        assert result.endswith(end)
        extra = "External step {detail}."
        result = decode.result_text(
            {"mode": "stream_only", "selected": 15, "stored": 12, "glitches": 3, "next_step": extra}
        )
        assert all(value in result for value in ("12", "3", extra))
        assert "without decoding" not in result and result.endswith(end)


def test_translating_backup_failure_does_not_change_the_preview_phase(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with using_catalog(load_catalog("de")):
        owner = QWidget()
        qtbot.addWidget(owner)
        dialog = decode.DecodeVerifyDialog(owner)
        qtbot.addWidget(dialog)
        dialog.show_items([{"path": "example.mp3", "status": "damaged"}])
        dialog.table.selectRow(0)
        phases: list[str] = []
        monkeypatch.setattr(dialog, "_automation", object)
        monkeypatch.setattr(dialog._runner, "start", lambda phase, work: phases.append(phase))
        monkeypatch.setattr(dialog, "refresh", lambda: None)
        dialog.replace_from_backup()
        assert phases == ["replace_preview"]
        dialog._on_failed(phases[0], "A {failure} & B")
        assert (
            dialog.status_label.text()
            == "Vergleich sicher beendet · nichts geändert: A {failure} & B"
        )
        dialog.shutdown()


def test_continue_message_keeps_the_service_limit_and_only_one_retry() -> None:
    result = {
        "mode": "stream_only",
        "status": "paused",
        "stop_reason": "read_again",
        "stored": 1,
        "read_again": 2,
        "limit": 12345,
        "next_step": (
            "2 MP3s couldn't be checked yet; Continue tries them again. "
            "Continue checks up to 12,345 more files. Detail {path}."
        ),
    }
    assert decode.result_text(result).startswith(
        "Paused: 2 MP3s couldn't be checked yet; Continue tries them again."
    )
    with using_catalog(load_catalog("de")):
        shown = decode.result_text(result)
        assert shown.count("2 MP3-Dateien") == 1
        assert "12.345 weitere Dateien" in shown and "Continue" not in shown
        assert "Detail {path}." in shown
        # The service must offer the limit before we mention it.
        assert "12.345" not in decode.result_text({**result, "next_step": None})
        assert "12.345" not in decode.result_text({**result, "mode": "missing", "next_step": None})
        assert "12.345 weitere Dateien" in decode.result_text({**result, "mode": "missing"})
        assert "12,345" in str(result["next_step"])
