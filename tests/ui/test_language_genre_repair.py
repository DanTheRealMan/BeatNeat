"""Genre repair reads the viewer's language while actions still use the recorded keys."""

from copy import deepcopy
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from beatneat.application import genre_repair
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import genre_group_view, genres_page
from beatneat.ui import review_messages as words
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.apply_summary import row_kind
from beatneat.ui.genre_repair_text import read_text
from beatneat.ui.genres_page import (
    GenresPage,
    evidence_text,
    progress_text,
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
def test_genre_repair_uses_record_ids_in_every_language(
    language: str, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    columns = []
    monkeypatch.setattr(
        genre_group_view,
        "remember_table_layout",
        lambda *args, **kwargs: columns.append(kwargs.get("column_ids")),
    )
    monkeypatch.setattr(genres_page, "confirm_write", lambda *_: False)
    rows = [deepcopy(_TRACK)]
    groups = genre_repair.groups(rows)
    groups["junk"]["files"] = 12000
    plan = {"plan_id": "keep-plan", "counts": {"files": 1, "fillable": 1}, "groups": groups}
    original = deepcopy(plan)
    previews = []

    class Service:
        def plan_genre_repair(self, **_kwargs: Any) -> dict[str, Any]:
            return {"rows": rows, "rows_total": 12000}

        def read_genres(self, **_kwargs: Any) -> dict[str, Any]:
            return {"remaining": 0}

        def preview_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
            kwargs.pop("progress")
            previews.append(kwargs)
            return {"confirmation_id": "current", "file_count": 1}

    with using_catalog(load_catalog(language)):
        page = GenresPage(Service)  # type: ignore[arg-type]
        qtbot.addWidget(page)
        page.resize(820, 720)
        page.show()
        page.show_plan(plan)
        assert page.job.label == "Repairing genres"
        assert job_name(page.job.label) != page.job.label
        card = page.cards.cards["junk"]
        assert card.name_label.text() != "Junk genre"
        assert card.count_label.text() == display_number(12000)
        page.open_group("junk")
        qtbot.waitUntil(lambda: page.tracks.table.rowCount() == 1)
        assert page.tracks.table.horizontalHeaderItem(1).text() != "Current genres"
        assert columns == [("File", "Current genres", "Proposed genres", "Source")]
        assert page.tracks.table.item(0, 0).text() == "A {n}.mp3"
        assert page.tracks.table.item(0, 1).text() == "Other"
        assert page.tracks.table.item(0, 3).text() != "Earliest backup"
        # The other genre is data: its name is offered and sent as it is.
        order = page.pane.order
        assert [action.text() for action in order.add_menu.actions()] == ["Genre {n}"]
        order.add_menu.actions()[0].trigger()
        order.buttons[("Rock", "remove")].click()
        assert "Genre {n}" in page.tracks.table.item(0, 2).text()
        assert page.start_repair()
        qtbot.waitUntil(lambda: not page.running)
        assert previews == [
            {
                "plan_id": "keep-plan",
                "reasons": ["junk"],
                "every_row": True,
                "genre_choices": {"17": ["Genre {n}"]},
            }
        ]
        assert plan == original
        assert page.width() <= 820
        assert page.repair_button.isVisible()
        assert page.repair_button.mapTo(page, page.repair_button.rect().topRight()).x() < 820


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
        from beatneat.ui.home_running import count_line, local_view

        page.job.begin(4)
        page._on_progress("execute", 4, 4, "updating Plex")
        view = local_view(page.job)
        assert words.WORK_PLEX() in view.detail and "Waiting for" not in view.detail
        assert "%" not in count_line(view) and "%" not in page.job.line()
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
        assert page.outcome.message_label.text() != "Cancelled. Nothing was written."
        assert page.outcome.isVisibleTo(page)


@pytest.mark.parametrize("language", _LANGUAGES)
def test_order_audit_and_progress_are_presented_from_structured_values(
    language: str, qtbot: QtBot
) -> None:
    with using_catalog(load_catalog(language)):
        page = GenresPage(lambda: None)  # type: ignore[arg-type,return-value]
        qtbot.addWidget(page)
        held = dict(
            _TRACK,
            reason="hierarchy",
            held="one_genre",
            source="musicbrainz_hierarchy",
            evidence={"note": "Artist note {n}"},
        )
        page.show_plan(
            {
                "kind": "hierarchy",
                "plan_id": "order",
                "status": "stopped",
                "counts": {"fillable": 1},
                "stats": {"total": 13000, "examined": 1000, "read_required": 1},
                "groups": genre_repair.groups([dict(held, held=None), held]),
            }
        )
        assert list(page.cards.cards) == ["hierarchy", "left_alone"]
        assert page.cards.cards["hierarchy"].name_label.text() != "Genre order differs"
        page.tracks.show_page([held], 0, 1, {})
        assert page.tracks.table.item(0, 3).text() != "MusicBrainz genre hierarchy"
        shown = [label.text() for label in page.pane.findChildren(QLabel)]
        assert any("Artist note {n}" in text for text in shown)
        assert not any("One genre" in text for text in shown)
        assert display_number(13000) in page.summary.note_label.text()
        # A part of the order is not repaired.
        assert not page.repair_button.isEnabled()
        assert "tracks" not in progress_text(0, 10, 0, noun="tracks")
        assert "Estimating" not in progress_text(0, 10, 0)
        assert "done around" not in progress_text(50, 100, 60, noun="tracks")
        assert "first backup" not in evidence_text(
            {"source": "backups", "evidence": {"kind": "journal"}}
        )
        assert "already" not in read_text({})
        assert "Cancelled" not in result_text({"status": "stopped", "resume": True}, cancelled=True)
        assert "Paused" not in result_text(
            {"status": "stopped", "stop_reason": "recovery_capacity"}
        )
        assert "Backups" not in recovery_text({"backup_bytes_needed": 1500000000})
        for phase in ("read", "execute", "undo"):
            page._on_failed(phase, "Provider {error}")
            text = page.outcome.message_label.text()
            assert "Provider {error}" in text and "stopped" not in text


@pytest.mark.parametrize("language", _LANGUAGES)
def test_recording_name_is_display_data_and_never_a_translated_key(language: str) -> None:
    with using_catalog(load_catalog(language)):
        row = {
            "source": "musicbrainz",
            "evidence": {"release": "Name {n}", "release_date": "1999-01-01"},
        }
        assert evidence_text(row) == "MusicBrainz: Name {n} (1999)"
        assert evidence_text({"source": "musicbrainz"}) != "MusicBrainz: the identified recording"
