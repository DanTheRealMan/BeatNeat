"""Genre repair reads the viewer's language while actions still use the recorded keys."""

from copy import deepcopy
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QListWidget
from pytestqt.qtbot import QtBot

from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import genres_page
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.apply_summary import row_kind
from beatneat.ui.genres_page import (
    GenresPage,
    counts_text,
    evidence_text,
    progress_text,
    read_text,
    recovery_text,
    result_text,
)

_LANGUAGES = ("de", "fr", "es", "pseudo")
_TRACK = {
    "record_id": 17,
    "path": r"M:\Music\Album\A {n}.mp3",
    "current": "Other",
    "reason": "junk",
    "proposed": "Rock",
    "values": ["Rock"],
    "choices": ["Genre {n}"],
    "source": "backups",
    "evidence": {"kind": "lost", "lost": ["Genre {n}"], "occurred_at": "2026-10-08"},
}


@pytest.mark.parametrize("language", _LANGUAGES)
def test_genre_repair_uses_record_ids_under_colliding_labels(
    language: str, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    columns = []
    monkeypatch.setattr(
        genres_page,
        "remember_table_layout",
        lambda *args, **kwargs: columns.append(kwargs.get("column_ids")),
    )
    plan = {
        "plan_id": "keep-plan",
        "counts": {"files": 1, "fillable": 1},
        "rows": [deepcopy(_TRACK)],
        "rows_total": 12000,
    }
    original = deepcopy(plan)
    previews = []

    class Service:
        def preview_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
            previews.append(kwargs)
            return {"confirmation_id": "current", "file_count": 1}

    with using_catalog(load_catalog(language)):
        page = GenresPage(Service)  # type: ignore[arg-type]
        qtbot.addWidget(page)
        page.show_plan(plan)
        assert page.plan_button.text() != "Audit again"
        assert page.table.accessibleName() != "Tracks the genre repair would change"
        assert page.table.horizontalHeaderItem(1).text() != "Current genres"
        assert columns == [("File", "Current genres", "Proposed genres", "Source", "Evidence")]
        assert page.table.item(0, 0).text() == "A {n}.mp3"
        assert page.table.item(0, 1).text() == "Other"
        assert page.table.item(0, 3).text() != "Earliest backup"
        assert "Genre {n}" in page.table.item(0, 4).text()
        assert display_number(12000) in page.status_label.text()
        assert page.job.label == "Repairing genres"
        assert job_name(page.job.label) != page.job.label
        for combo, key in ((page.reason_filter, "junk"), (page.source_filter, "backups")):
            index = combo.findData(key)
            assert index > 0
            combo.blockSignals(True)
            combo.setItemText(index, combo.itemText(0))
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

        def choose(dialog: QDialog) -> int:
            assert dialog.windowTitle() != "Choose genres"
            listing = dialog.findChild(QListWidget, "genresChooseList")
            assert listing.accessibleName() != "The genres this track gets"
            assert listing.item(1).text() == "Genre {n}"
            listing.item(0).setCheckState(Qt.CheckState.Unchecked)
            listing.item(1).setCheckState(Qt.CheckState.Checked)
            listing.item(1).setText("Rock")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(QDialog, "exec", choose)
        assert page.choose_genres(0)
        assert "Genre {n}" in page.table.item(0, 2).text()
        assert page.start_preview()
        qtbot.waitUntil(lambda: not page.running)
        assert previews == [
            {
                "plan_id": "keep-plan",
                "reasons": ["junk"],
                "sources": ["backups"],
                "genre_choices": {"17": ["Genre {n}"]},
            }
        ]
        assert page.repair_button.isEnabled()
        assert "ready to repair" not in page.status_label.text()
        assert plan == original
        page.resize(820, 720)
        page.show()
        qtbot.waitUntil(lambda: page.repair_button.isVisible())
        assert page.width() <= 820
        assert page.repair_button.geometry().right() < page.width()


@pytest.mark.parametrize("language", _LANGUAGES)
def test_genre_confirmation_keeps_the_exact_rows_and_cancel(
    language: str, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    preview = {
        "confirmation_id": "original",
        "file_count": 7,
        "by_source": {"backups": 7},
        "samples": {"backups": [deepcopy(_TRACK) for _ in range(7)]},
        "recovery": {"backup_bytes_needed": 1_500_000_000, "fits": False},
        "path_skipped": [{"path": "held.mp3", "message": "Operator {value}"}],
        "renamed_to_fit_count": 1,
        "renamed_to_fit": [{"from": "Long.mp3", "to": "L.mp3"}],
    }
    prior = deepcopy(preview)
    with using_catalog(load_catalog(language)):
        page = GenresPage(lambda: None)  # type: ignore[arg-type,return-value]
        qtbot.addWidget(page)
        spec = page.confirmation_spec(preview, exact_paths=True, synchronize_plex=False)
        assert spec.title != "Repair the genres of 7 tracks"
        assert spec.confirm_label != "Repair 7 genres"
        assert all("Plex" not in step for step in spec.steps)
        assert "Plex" in page.confirmation_spec(preview).steps[-1]
        assert len(spec.rows) == 8
        assert len(page.confirmation_spec(preview).rows) == 7
        first = spec.rows[0]
        assert first.kind == row_kind(first) == "genres"
        assert first.field != "Genre · Earliest backup"
        assert first.before == "Other" and first.after == "Rock"
        assert first.tooltip.startswith(str(_TRACK["path"]) + "\n")
        assert "Genre {n}" in first.tooltip
        assert spec.rows[-1].after == "L.mp3"
        assert "Operator {value}" in spec.problems[-1]
        assert "do not fit" not in spec.problems[0]
        monkeypatch.setattr(genres_page, "confirm_write", lambda *_: False)
        assert not page.confirm_preview(preview)
        assert not page.running and preview == prior
        assert page.status_label.text() != "Nothing was written."


@pytest.mark.parametrize("language", _LANGUAGES)
def test_order_audit_and_progress_are_presented_from_structured_values(
    language: str, qtbot: QtBot
) -> None:
    with using_catalog(load_catalog(language)):
        page = GenresPage(lambda: None)  # type: ignore[arg-type,return-value]
        qtbot.addWidget(page)
        page.show_plan(
            {
                "kind": "hierarchy",
                "plan_id": "order",
                "status": "stopped",
                "counts": {"fillable": 1},
                "stats": {"total": 13000, "examined": 1000, "read_required": 1},
                "rows": [
                    dict(
                        _TRACK,
                        held="one_genre",
                        source="musicbrainz_hierarchy",
                        evidence={"note": "Artist note {n}"},
                    )
                ],
            }
        )
        assert page.reason_filter.itemText(1) != "Genre order differs"
        assert page.reason_filter.itemData(1) == "hierarchy"
        assert page.source_filter.itemData(1) == "musicbrainz_hierarchy"
        assert page.table.item(0, 3).text() != "MusicBrainz genre hierarchy"
        assert "One genre" not in page.table.item(0, 4).text()
        assert "Artist note {n}" in page.table.item(0, 4).text()
        assert display_number(13000) in page.counts_label.text()
        assert not page.preview_button.isEnabled()
        assert not page.start_preview()
        assert "tracks planned" not in progress_text(0, 10, 0, noun="tracks planned")
        assert "Estimating" not in progress_text(0, 10, 0)
        assert "done around" not in progress_text(50, 100, 60, noun="tracks checked")
        assert "first backup" not in evidence_text(
            {"source": "backups", "evidence": {"kind": "journal"}}
        )
        assert "already" not in read_text({})
        assert "rules" not in counts_text({})
        assert "future 2" in counts_text({"files": 2, "by_reason": {"future": 2}})
        assert "Cancelled" not in result_text({"status": "stopped", "resume": True}, cancelled=True)
        assert "Paused" not in result_text(
            {"status": "stopped", "stop_reason": "recovery_capacity"}
        )
        assert "Backups" not in recovery_text({"backup_bytes_needed": 1500000000})
        page._on_failed("preview", "Provider {error}")
        assert "Provider {error}" in page.status_label.text()
        assert "stopped" not in page.status_label.text()
        page._on_failed("future", "Provider {error}")
        assert "future" in page.status_label.text()
        assert "Provider {error}" in page.status_label.text()
        assert "stopped" not in page.status_label.text()
        assert page.findChild(QLabel, "genresWhatLabel").text() != genres_page.WHAT_IT_DOES


@pytest.mark.parametrize("language", _LANGUAGES)
def test_recording_name_is_display_data_and_never_a_translated_key(language: str) -> None:
    with using_catalog(load_catalog(language)):
        row = {
            "source": "musicbrainz",
            "evidence": {"release": "Name {n}", "release_date": "1999-01-01"},
        }
        assert evidence_text(row) == "MusicBrainz: Name {n} (1999)"
        assert evidence_text({"source": "musicbrainz"}) != "MusicBrainz: the identified recording"
