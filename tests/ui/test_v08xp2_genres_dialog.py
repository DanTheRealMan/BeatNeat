"""0.8.21: Tools > Tags and names > Genres (the plan, the one write
confirmation, Pause / Continue / Stop and the percent and time-left line of ruling (ds))."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QListWidget, QPushButton

from beatneat.config import UserSettings
from beatneat.ui import write_confirmation
from beatneat.ui.genre_settings import GenreSettingsGroup
from beatneat.ui.genres_page import (
    GenresPage,
    PauseToken,
    counts_text,
    duration_text,
    evidence_text,
    progress_text,
    recovery_text,
)
from beatneat.ui.job_choices import answer_with
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace

_ROWS = [
    {
        "record_id": 1,
        "path": "M:\\Music\\A\\One.mp3",
        "current": "BadMusic",
        "reason": "junk",
        "proposed": "Rock",
        "source": "musicbrainz",
        "values": ["Rock"],
        "choices": ["Soft Rock"],
        "held": None,
        "evidence": {"release": "Rumours", "release_date": "1977-02-04"},
    },
    {
        "record_id": 2,
        "path": "M:\\Music\\B\\Two.mp3",
        "current": "Hard Rock/Rock Music",
        "reason": "list",
        "proposed": "Hard Rock",
        "source": "value",
        "values": ["Hard Rock", "Rock"],
        "held": None,
        "evidence": {"kind": "most_applicable", "order": ["Hard Rock", "Rock"]},
    },
]
_PLAN = {
    "plan_id": "a" * 32,
    "status": "planned",
    "counts": {
        "files": 2,
        "fillable": 2,
        "needs_several": 0,
        "several": 1,
        "more_genres_possible": 1,
        "no_source": 0,
        "by_reason": {"junk": 1, "list": 1},
        "by_source": {"musicbrainz": 1, "value": 1},
    },
    "rows": _ROWS,
    "rows_total": 2,
    "recovery": {"backup_bytes_needed": 5_000_000_000, "folder_bytes_now": 1e12, "fits": True},
}


class _Service:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.batches = threading.Event()
        self.release = threading.Event()
        self.written = 0

    def plan_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(f"plan:{kwargs.get('plan_id')}:{kwargs.get('reasons')}")
        return dict(_PLAN)

    def preview_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append("preview")
        return {
            "confirmation_id": "c" * 64,
            "file_count": 1,
            "by_source": {"musicbrainz": 1},
            "samples": {"musicbrainz": [_ROWS[0]]},
            "recovery": {"backup_bytes_needed": 5_000_000, "fits": True},
        }

    def execute_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append("execute")
        progress = kwargs["progress"]
        is_cancelled = kwargs["is_cancelled"]
        written = 0
        for batch in range(self.written, 3):
            if is_cancelled():
                return {
                    "status": "stopped",
                    "written": written,
                    "remaining": 3 - self.written,
                    "resume": {"confirmation_id": kwargs["confirmation_id"]},
                }
            progress(batch, 3, f"batch {batch + 1}")
            self.batches.set()
            self.release.wait(5)
            written += 1
            self.written += 1
        progress(3, 3, "done")
        return {
            "status": "completed",
            "written": written,
            "remaining": 0,
            "outcomes": {},
            "undo": {"available": True, "operation_ids": ["b" * 32]},
        }

    def undo_genre_repair(self, operation_id: str) -> dict[str, Any]:
        self.calls.append(f"undo:{operation_id}")
        return {"restored_count": 2}


def test_progress_is_a_share_of_the_whole_with_the_time_left() -> None:
    now = datetime(2026, 11, 14, 14, 20)
    text = progress_text(31_700, 85_738, 2_820.0, now=now)
    assert text.startswith("31,700 of 85,738 files done · 37% · about ")
    assert "left · done around " in text
    # 0.8.61: "Estimating…" until about 3% or 20 items are done.
    assert progress_text(0, 10, 0.0) == "0 of 10 files done · 0% · Estimating…"
    assert progress_text(10, 1_000, 5.0) == "10 of 1,000 files done · 1% · Estimating…"
    assert "Estimating" not in progress_text(30, 1_000, 5.0)
    assert progress_text(10, 10, 99.0) == "10 of 10 files done · 100%"
    assert duration_text(4_800) == "1 h 20 min" and duration_text(20) == "under a minute"
    assert duration_text(3_600) == "1 h" and duration_text(720) == "12 min"


def test_the_pause_token_leaves_paused_time_out() -> None:
    token = PauseToken()
    token.pause()
    assert token.paused
    time.sleep(0.05)
    token.resume()
    assert token.paused_seconds >= 0.04 and not token.is_cancelled()
    token.stop()
    assert token.is_cancelled()


def test_texts_name_sources_without_codes() -> None:
    assert evidence_text(_ROWS[0]) == "MusicBrainz: Rumours (1977)"
    assert evidence_text(_ROWS[1]) == "Most applicable first: Hard Rock, Rock"
    text = counts_text(_PLAN["counts"])
    assert "Junk genre 1" in text and "MusicBrainz 1" in text
    # 0.8.36 part LM: several genres are written, and the other genres can be added.
    assert "1 get several genres" in text and "Choose genres" in text
    assert "5.0 GB" in recovery_text(_PLAN["recovery"])


def test_the_tool_is_listed_under_tags_and_names() -> None:
    tool = TOOLS_BY_KEY["genres"]
    assert (tool.group, tool.opens, tool.name) == ("tags", "run", "Genres")


def test_plan_confirm_pause_continue_and_finish(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del tmp_path
    service = _Service()
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.repair_button.isEnabled()
    dialog.start_plan()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=10_000)
    assert dialog.table.item(0, 2).text() == "Rock (+1 possible)"
    assert dialog.table.item(1, 2).text() == "Hard Rock · Rock"
    assert dialog.table.item(0, 3).text() == "MusicBrainz"
    assert "2 can be repaired now" in dialog.counts_label.text()
    assert dialog.preview_button.isEnabled()
    assert not dialog.repair_button.isEnabled()

    seen: list[Any] = []

    def confirm(parent: Any, spec: Any, **_options: object) -> bool:
        seen.append(spec)
        return True

    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", confirm)
    assert dialog.steps.current == 1
    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.repair_button.isEnabled(), timeout=10_000)
    assert dialog.steps.current == 2
    assert service.calls == ["plan:None:None", "preview"]
    assert seen == []
    dialog.repair_button.click()
    qtbot.waitUntil(lambda: service.batches.is_set(), timeout=10_000)
    (spec,) = seen
    # 0.9.8: one track (it read "1 tracks"); the button counts tracks (it read "1 genres").
    assert spec.title == "Repair the genres of 1 track"
    assert spec.confirm_label == "Repair the genres of 1 track"
    assert spec.rows[0].after == "Rock" and spec.rows[0].before == "BadMusic"
    assert isinstance(spec, write_confirmation.WriteConfirmationSpec)
    # 0.8.22: the shared controls act on the repair's job. 0.8.61: Pause, Continue and
    # Cancel (no Stop); Pause ends after the batch being written and keeps the rest.
    assert dialog.pause_button.isEnabled() and dialog.pause_button.text() == "Pause"
    assert dialog.continue_button.text() == "Continue" and not dialog.continue_button.isEnabled()
    assert dialog.cancel_button.text() == "Cancel…" and dialog.cancel_button.isEnabled()
    assert dialog.findChild(QPushButton, "genresStopButton") is None
    dialog.toggle_pause()
    assert dialog.job.state == "stopping" and not dialog.pause_button.isEnabled()
    assert dialog.job.line().startswith("Pausing at the next safe point")
    assert "Pausing after the batch" in dialog.status_label.text()
    service.release.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    # Paused: the worker let go; what was written stays and Continue repairs the rest.
    assert dialog.job.state == "stopped" and dialog.continue_button.isEnabled()
    assert dialog.job.line().startswith("Paused · ") and "of 3 files done" in dialog.job.line()
    assert "Paused with 2 left" in dialog.status_label.text()
    dialog.continue_button.click()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    # Nothing repeated, nothing skipped: batch 1 once, then batches 2 and 3.
    assert service.calls[-2:] == ["execute", "execute"] and service.written == 3
    assert "Repaired the genres of 2 tracks" in dialog.status_label.text()
    dialog.shutdown()


def test_pause_ends_after_the_batch_and_continue_uses_its_confirmation(qtbot: Any) -> None:
    service = _Service()
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.start_execute("c" * 64, 3)
    qtbot.waitUntil(lambda: service.batches.is_set(), timeout=10_000)
    assert "%" in dialog.status_label.text()
    dialog.stop()
    service.release.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert "Paused with" in dialog.status_label.text()
    assert service.written == 1
    assert dialog.continue_button.isEnabled()
    dialog.continue_button.click()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert service.calls == ["execute", "execute"]
    assert service.written == 3
    dialog.shutdown()


def test_cancel_asks_then_forgets_the_rest_and_keeps_what_was_written(qtbot: Any) -> None:
    """0.8.61: Cancel asks first (the question points to available Undo actions), ends
    after the batch being written, and leaves nothing to continue."""

    service = _Service()
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.start_execute("c" * 64, 3)
    qtbot.waitUntil(lambda: service.batches.is_set(), timeout=10_000)
    with answer_with(cancel=False) as asked:
        dialog.cancel_button.click()
    assert dialog.job.state == "running" and asked
    question = asked[-1]
    assert question.title == "Cancel: Repairing genres"
    assert "Check Activity for available Undo actions." in question.detail
    with answer_with(cancel=True):
        dialog.cancel_button.click()
    assert dialog.job.state == "cancelling"
    service.release.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert service.written == 1 and not dialog.continue_button.isEnabled()
    assert "Cancelled with 2 left" in dialog.status_label.text()
    assert (
        "stay written. You can undo a batch in Activity while its verified backups are kept."
        in dialog.status_label.text()
    )
    dialog.shutdown()


def test_a_new_preview_asks_when_a_paused_repair_can_continue(qtbot: Any) -> None:
    """0.8.61: Start (a new preview) asks Continue or Start over while a repair is paused."""

    service = _Service()
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.start_plan()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=10_000)
    dialog.start_execute("c" * 64, 3)
    qtbot.waitUntil(lambda: service.batches.is_set(), timeout=10_000)
    dialog.stop()
    service.release.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    with answer_with(start=None) as asked:
        assert not dialog.start_preview()
    assert asked[-1].continue_label.startswith("Continue from ")
    assert dialog.continue_button.isEnabled()
    with answer_with(start="start_over"):
        assert dialog.start_preview()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert service.calls[-1] == "preview" and not dialog.job.can_continue()
    dialog.shutdown()


def test_shutdown_stops_a_running_repair(qtbot: Any) -> None:
    other = _Service()
    second = GenresPage(lambda: other)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(second)
    second.start_execute("c" * 64, 3)
    qtbot.waitUntil(lambda: other.batches.is_set(), timeout=10_000)
    second.shutdown()
    other.release.set()
    assert not second.isVisible()


def test_genres_opens_a_page_and_undo_uses_the_receipt(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    service = _Service()
    service.release.set()
    legacy: list[str] = []
    writes: list[str] = []
    callbacks = ToolsCallbacks(legacy.append, lambda _topic: None, lambda: None, writes.append)
    workspace = ToolsWorkspace(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        lambda: service,
        callbacks,
        plex_enabled=lambda: False,
        defer_reads=lambda: False,
    )
    qtbot.addWidget(workspace)
    workspace.open_tool("genres")
    page = workspace.pages.currentWidget()
    assert isinstance(page, GenresPage)
    assert not page.isWindow()
    assert not legacy
    seen: list[str] = []

    def confirm(
        _parent: Any, spec: write_confirmation.WriteConfirmationSpec, **_options: object
    ) -> bool:
        seen.append(spec.confirm_label)
        return True

    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", confirm)
    assert page.start_execute("c" * 64, 3)
    qtbot.waitUntil(lambda: page.steps.current == 4, timeout=10_000)
    page.undo_button.click()
    qtbot.waitUntil(lambda: not page.running, timeout=10_000)
    assert seen == ["Undo batch"]
    assert service.calls == ["execute", f"undo:{'b' * 32}"]
    assert writes == ["genres", "genres"]
    page.back_requested.emit()
    assert workspace.pages.currentIndex() == 0


def test_refused_rows_are_counted_and_shown_as_left_alone(qtbot: Any) -> None:
    counts = {**_PLAN["counts"], "refused": 2}
    assert "2 are left alone because the rules would change their letters" in counts_text(counts)
    service = _Service()
    refused = {
        **_ROWS[0],
        "record_id": 3,
        "current": "80's",
        "reason": "refused",
        "proposed": None,
        "source": "none",
        "values": ["80's"],
        "held": "refused",
        "evidence": {"kind": "refused", "note": "the rules would change its letters or digits"},
    }
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.show_plan({**_PLAN, "rows": [refused], "rows_total": 1})
    assert dialog.table.item(0, 2).text() == "Left alone (the rules would change its letters)"
    assert dialog.table.item(0, 1).text() == "80's"


def test_the_pre_review_picks_a_tracks_genres(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """0.8.36 part LM: Choose genres… offers a track's genres and the others its evidence names;
    the preview binds the pick (genre_choices)."""

    monkeypatch.setattr(
        "beatneat.ui.genres_page.confirm_write", lambda parent, spec, **_options: False
    )
    service = _Service()
    seen: list[Any] = []
    original = service.preview_genre_repair

    def preview(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs.get("genre_choices"))
        return original(**kwargs)

    service.preview_genre_repair = preview  # type: ignore[method-assign]
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.start_plan()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=10_000)
    assert dialog.genre_options(0) == ("1", [("Rock", True), ("Soft Rock", False)])
    dialog.set_choice("1", ["Rock", "Soft Rock"])
    assert dialog.table.item(0, 2).text() == "Rock · Soft Rock (your choice)"
    assert dialog.genre_options(0) == ("1", [("Rock", True), ("Soft Rock", True)])
    dialog.start_preview()
    qtbot.waitUntil(lambda: bool(seen), timeout=10_000)
    assert seen[0] == {"1": ["Rock", "Soft Rock"]}
    dialog.set_choice("1", [])
    assert dialog.table.item(0, 2).text() == "Rock (+1 possible)"
    assert dialog.genre_options(5) is None


def test_chosen_genres_keep_the_source_values_when_captions_change(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def choose(dialog: QDialog) -> QDialog.DialogCode:
        listing = dialog.findChild(QListWidget, "genresChooseList")
        assert listing is not None
        for index in range(listing.count()):
            item = listing.item(index)
            item.setText("Glimble")
            item.setCheckState(Qt.CheckState.Checked)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", choose)
    dialog = GenresPage(lambda: _Service())  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.show_plan(_PLAN)
    assert dialog.choose_genres(0)
    assert dialog.genre_options(0) == ("1", [("Rock", True), ("Soft Rock", True)])


def test_genre_order_audit_runs_explicitly_and_pages_the_read_only_plan(qtbot: Any) -> None:
    audit_id = "d" * 32
    hierarchy = {
        "plan_id": audit_id,
        "kind": "hierarchy",
        "status": "planned",
        "counts": {"files": 2, "fillable": 2, "by_reason": {"hierarchy": 2}},
        "stats": {"total": 12, "examined": 10, "read_required": 2},
        "rows_total": 2,
        "rows": [
            {
                "record_id": 3,
                "path": "M:\\Music\\Example\\Single.mp3",
                "reason": "hierarchy",
                "source": "musicbrainz_hierarchy",
                "current_genres": ["Rock", "Shoegaze"],
                "values": ["Shoegaze", "Rock"],
                "proposed": "Shoegaze",
                "evidence": {"note": "Shoegaze is a subgenre of Rock"},
            }
        ],
    }
    owner_thread = threading.get_ident()
    requests: list[tuple[str | None, bool, object]] = []
    threads: list[int] = []
    previews: list[dict[str, Any]] = []

    class HierarchyAuditService(_Service):
        def plan_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
            plan_id = kwargs.get("plan_id")
            requested = bool(kwargs.get("compare_hierarchy"))
            requests.append((plan_id, requested, kwargs.get("reasons")))
            threads.append(threading.get_ident())
            return hierarchy if requested or plan_id == audit_id else dict(_PLAN)

        def preview_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
            previews.append(kwargs)
            return super().preview_genre_repair(**kwargs)

    service = HierarchyAuditService()
    dialog = GenresPage(lambda: service)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    dialog.show()

    dialog.order_audit_button.click()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 1 and not dialog.running, timeout=10_000)

    assert requests == [(None, True, None)]
    assert threads[0] != owner_thread
    assert "Checked 10 of 12 tracks" in dialog.counts_label.text()
    assert "2 need Read every genre" in dialog.counts_label.text()
    assert dialog.table.item(0, 1).text() == "Rock · Shoegaze"
    assert dialog.table.item(0, 2).text() == "Shoegaze · Rock"
    assert dialog.table.item(0, 3).text() == "MusicBrainz genre hierarchy"
    assert dialog.table.item(0, 4).text() == "Shoegaze is a subgenre of Rock"
    assert "Showing the first 1 of 2 tracks" in dialog.status_label.text()
    assert not dialog.choose_button.isEnabled()
    assert dialog.preview_button.isEnabled()
    assert not dialog.repair_button.isEnabled()
    assert dialog.start_preview()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert previews[-1]["plan_id"] == audit_id
    assert callable(previews[-1]["is_cancelled"])
    assert callable(previews[-1]["progress"])
    assert "genre_choices" not in previews[-1]
    assert dialog.repair_button.isEnabled()

    dialog.reason_filter.setCurrentIndex(dialog.reason_filter.findData("hierarchy"))
    qtbot.waitUntil(lambda: len(requests) == 2 and not dialog.running, timeout=10_000)
    assert requests[-1] == (audit_id, False, ["hierarchy"])

    dialog.plan_button.click()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2 and not dialog.running, timeout=10_000)
    assert requests[-1] == (None, False, None)
    assert dialog.preview_button.isEnabled()
    dialog.shutdown()


def test_discogs_style_offer_setting_loads_and_returns_a_boolean(qtbot: Any) -> None:
    group = GenreSettingsGroup(UserSettings())
    control = group.controls["genre_discogs_styles"]
    assert isinstance(control, QCheckBox)
    qtbot.addWidget(control)
    assert control.objectName() == "genreDiscogsStylesCheckBox"
    assert group.values()["genre_discogs_styles"] is True

    control.setChecked(False)
    assert group.values()["genre_discogs_styles"] is False

    group.set_values(UserSettings(genre_discogs_styles=True))
    assert control.isChecked()
