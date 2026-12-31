"""Audio checks display drafts without changing command, record or column identities."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget

from beatneat.automation.integrity_check_results import IntegrityCoverage
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import decode_verify_dialog as decode
from beatneat.ui.integrity_check_page import IntegrityCheckPage
from beatneat.ui.integrity_recheck import JOB_LABEL, IntegrityRecheck


@pytest.mark.parametrize(
    ("language", "title", "file", "damaged"),
    [
        ("de", "Vollständig dekodieren", "Datei", "Beschädigt"),
        ("fr", "Décodage complet", "Fichier", "Endommagé"),
        ("es", "Decodificación completa", "Archivo", "Dañado"),
    ],
)
def test_decode_choices_and_selected_records_keep_their_keys(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    title: str,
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
        dialog = decode.DecodeVerifyPage(owner)
        qtbot.addWidget(dialog)
        assert dialog.header.title_label.text() == dialog.accessibleName() == title
        assert layouts["decode-verification-findings"] == decode.HEADERS
        assert dialog.table.horizontalHeaderItem(0).text() == file
        assert dialog.mode.cards["all"].button.text() != "Every file again"
        for mode in ("missing", "not_verified_since", "all", "stream_only"):
            dialog.mode.set_value(mode)
            assert dialog.mode.value() == mode
            assert dialog.since.isHidden() == (mode != "not_verified_since")
            assert dialog.workers.isHidden() == (mode != "stream_only")
        path = "Bär & Élise {n}.flac"
        # A sound that is not the recorded one is said in words; the other texts stay as they are.
        detail = "Frame {title} & <fingerprint>"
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


def test_the_integrity_check_writes_its_counts_as_the_language_does(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with using_catalog(load_catalog("de")):
        recheck = IntegrityRecheck(lambda: pytest.fail("No service needed"))
        page = IntegrityCheckPage(recheck, factory)
        qtbot.addWidget(page)
        # The job's name in lists and logs is a key: it stays as it is.
        assert recheck.run_job.job.label == JOB_LABEL == "Checking files for damage"
        counts = IntegrityCoverage(tracks=20_000, checked=15_250, outdated=13_245)
        page._on_counts("counts", (counts, "", counts.tracks, counts.away, False))
        assert display_number(13_245) == "13.245"
        assert "13.245" in page.coverage.text() and "15.250" in page.coverage.text()
        assert "13.245" in page.summary.headline_label.text()
        page.shutdown()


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
        dialog = decode.DecodeVerifyPage(owner)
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
        assert dialog.status_text == "Vergleich sicher beendet · nichts geändert: A {failure} & B"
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
