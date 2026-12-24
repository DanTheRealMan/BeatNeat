"""Tools artwork and credit labels are separate from source, selection and write data."""

from types import SimpleNamespace

import pytest
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.cover_facts_dialog import CoverFactsDialog, coverage_text, result_text


@pytest.mark.parametrize(
    ("language", "title", "count", "done"),
    [
        ("de", "Coverdaten lesen", "1.200", "Keine Datei"),
        ("fr", "Lire les données des pochettes", "1\u202f200", "Aucun fichier"),
        ("es", "Leer datos de portadas", "1200", "Ningún archivo"),
        ("pseudo", "", "1,200", ""),
    ],
)
def test_read_cover_facts_renders_counts_but_keeps_the_job_and_progress(
    qtbot: QtBot, language: str, title: str, count: str, done: str
) -> None:
    coverage = {"tracks_with_facts": 25, "tracks_in_scope": 1200, "tracks_without_facts": 1175}
    result = {"selected": 3, "by_outcome": {"picture": 2, "changed_since_scan": 1}}
    with using_catalog(load_catalog(language)):
        dialog = CoverFactsDialog(lambda: pytest.fail("No real service"))
        qtbot.addWidget(dialog)
        try:
            assert dialog.windowTitle() != "Read cover facts"
            if title:
                assert dialog.windowTitle() == title
            assert dialog.read.run_job.job.label == "Reading cover facts"
            assert "read progress" not in dialog.progress_bar.accessibleName()
            dialog._on_coverage("coverage", coverage)
            assert count in coverage_text(coverage)
            assert dialog.start_button.text() != "Read the remaining 1,175"
            text = result_text(result)
            assert done in text and "No file changed" not in text
            assert result["by_outcome"]["changed_since_scan"] == 1
        finally:
            dialog.shutdown()


def test_cover_facts_only_translates_the_exact_operation_progress() -> None:
    from beatneat.ui.cover_facts_dialog import _read_line

    progress = {"done": 5, "total": 12, "message": "Read 5 of 12 tracks."}
    job = SimpleNamespace(
        run={"progress": progress},
        job=SimpleNamespace(line=lambda: "42 %"),
        line=lambda: progress["message"] + " · 42 %",
    )
    with using_catalog(load_catalog("fr")):
        assert _read_line(job) == "5 morceaux lus sur 12. · 42 %"
        for message in ("Read 5 of 19 tracks.", "Other {n}"):
            progress["message"] = message
            assert _read_line(job) == job.line()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_credit_and_frame_rows_separate_their_data_from_shared_labels(language: str) -> None:
    from beatneat.ui import credit_details
    from beatneat.ui.tool_catalog import CommentFramesTool, CreditsTool

    title = "Credits lost"
    path = "User/{name}.mp3"
    item = {
        "path": path,
        "status": "lost",
        "repairable": True,
        "planned": {"changes": [{"field": "producer", "before": [title], "after": ["A; B"]}]},
        "reason": "Keep this finding {x}",
        "evidence": {"kind": "retained_backup"},
    }
    copied = {
        "path": path,
        "status": "copied",
        "frame": {"value": title},
        "trailer": {"present": True, "comment": "{n}"},
        "reason": "no_evidence",
        "reasons": [{"code": "no_evidence", "message": "Other {x}"}],
    }
    with using_catalog(load_catalog(language)):
        row = CreditsTool()._row(item)
        assert row.selectable and row.key == path and row.payload is item
        assert row.why != title and row.cells[2] != "Retained backup"
        details = credit_details.file_details_text(item)
        assert '"Credits lost"' in details and '"A; B"' in details
        assert "Keep this finding {x}" in details
        assert "Planned changes:" not in details
        frame = CommentFramesTool()._row(copied)
        assert not frame.selectable and frame.payload is copied
        assert frame.cells[1:3] == ('"Credits lost"', '"{n}"')
        assert "Copied by a write" not in frame.why
        text = credit_details.frame_details_text(copied)
        # 0.9.8: the details name no raw reason codes.
        assert "Other {x}" in text and "no_evidence" not in text
        assert "ID3v1 trailer:" not in text
        assert credit_details.STATUS_LABELS["lost"] == title


def test_known_reason_codes_keep_custom_wording_and_translate_only_current_builtins() -> None:
    from beatneat.application.credits_audit import NOT_REPAIRED_REASONS
    from beatneat.ui import credit_details

    with using_catalog(load_catalog("es")):
        for code, english in NOT_REPAIRED_REASONS.items():
            displayed = credit_details.not_repaired_reason({}, code)
            assert displayed and displayed != english
            item = {"not_repaired_reasons": [{"code": code, "message": english}]}
            assert credit_details.not_repaired_reason(item, code) == displayed
            item["not_repaired_reasons"][0]["message"] += " Legacy."
            assert credit_details.not_repaired_reason(item, code) == english + " Legacy."
        assert credit_details.code_text("unknown_value") == "unknown value"
        assert credit_details.field_label("TXXX:User-defined {n}") == "TXXX:User-defined {n}"


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_cover_source_labels_can_collide_without_changing_the_reviewed_picture(
    qtbot: QtBot, language: str
) -> None:
    from beatneat.ui.cover_only_dialog import COVER_SOURCES, CoverSourcePicker

    with using_catalog(load_catalog(language)):
        picker = CoverSourcePicker(("file", "url"), require_url_sha256=True)
        qtbot.addWidget(picker)
        assert picker.source_combo.itemText(0) != "Image file"
        assert "Image file" in {title for _, title, _ in COVER_SOURCES}
        picker.source_combo.setItemText(1, picker.source_combo.itemText(0))
        picker.set_source("url")
        url = "https://example.invalid/image.png"
        picker.url_edit.setText(url)
        assert picker.problem() and "Enter the image" not in picker.problem()
        assert picker.source() == "url"
        picker.url_sha_edit.setText("AB" * 32)
        assert picker.problem() is None
        assert picker.cover_only_arguments() == {"image_url": url, "sha256": "ab" * 32}
        assert url in picker.describe()


def test_cover_preview_and_undo_keep_path_and_backup_scope_exact() -> None:
    from beatneat.ui.cover_only_dialog import cover_undo_spec, cover_write_spec

    path = "User/Front {n}.mp3"
    data = {
        "cohort_paths": [path],
        "source": path,
        "scope": "exact",
        "selected_width": 1200,
        "selected_height": 1000,
        "embedded_width": 600,
        "embedded_height": 500,
        "content_type": "image/jpeg",
        "source_trim_paths": [path],
        "backup_retained": False,
        "recovery_capacity": {"warning": "Custom {n}"},
    }
    with using_catalog(load_catalog("es")):
        spec = cover_write_spec(data)
        assert "1 canción" in spec.title
        assert "1200 \u00d7 1000" in spec.summary and "600 \u00d7 500" in spec.summary
        assert path in spec.rows[0].tooltip
        assert "Custom {n}" in spec.plain_text()
        assert "no se pueden deshacer" in spec.reversibility
        assert any("MP3" in item and path in item for item in spec.problems)
        assert "2 archivos" in cover_undo_spec(2).title
        assert data["cohort_paths"] == [path] and not data["backup_retained"]


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_cover_filters_and_policy_use_the_finding_even_when_result_captions_collide(
    language: str,
) -> None:
    from dataclasses import replace
    from pathlib import Path

    from beatneat.ui.tool_run_labels import adapter_text
    from beatneat.ui.write_cover_page import (
        AuditedCover,
        ReviewedCover,
        WriteCoverTool,
        cover_review_row,
    )

    current = AuditedCover(
        Path("Up to date.mp3"),
        "Up to date",
        "Cover now",
        "album",
        cover_size=(1700, 1700),
        cover_digest="same",
    )
    selected = ReviewedCover({}, (1700, 1700), "same", b"", "Reviewed cover")
    with using_catalog(load_catalog(language)):
        same = cover_review_row(current, selected, keep_larger=True, skip_identical=True)
        locked = cover_review_row(
            current, selected, keep_larger=True, skip_identical=True, policy="never_change"
        )
        bigger = cover_review_row(
            current,
            replace(selected, size=(1200, 1200), digest="other"),
            keep_larger=True,
            skip_identical=True,
        )
        fresh = cover_review_row(
            current, replace(selected, digest="other"), keep_larger=True, skip_identical=True
        )
        assert same.cells[:2] == ("Cover now", "Up to date")
        assert same.cells[-1] != "Up to date"
        assert not same.selectable and not locked.selectable and "Never change" not in locked.why
        assert bigger.selectable and bigger.needs_choice
        assert adapter_text(WriteCoverTool, "Cover now") != "Cover now"
        match = WriteCoverTool.filters[0].match
        assert match is not None
        for row, expected in (
            (same, "same"),
            (locked, "kept"),
            (bigger, "choice"),
            (fresh, "new"),
        ):
            colliding = replace(row, cells=(*row.cells[:-1], "Up to date"))
            assert {key for key in ("new", "same", "choice", "kept") if match(colliding, key)} == {
                expected
            }
