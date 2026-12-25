"""No row of the Tools list says OK while a file of the Library was not checked (0.9.9).

The check-up counts saved facts. A file that the last scan did not find or could not read has none,
so a row without findings names these files instead. Synthetic files; a temporary library.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_no_result_counts import _measured, _store

from beatneat.application.library_checkup import run_checkup
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON
from beatneat.db.library_checkup_repository import CheckupRecord, CheckupRepository
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.tool_words import badge_words
from beatneat.ui.tools_list import check_now, row_facts

__all__ = ["library"]

_CHECKED = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
# Per row: how many of the three files below its check never opened.
_LEFT = {
    "content_mismatch": 3,
    "duration_header": 1,
    "final_frames": 1,
    "flac_rebuild": 1,
    "genres": 3,
    "integrity": 3,
    "look_alikes": 3,
    "lossless": 1,
    "research": 3,
}
_MISSING = [
    {"relative": "Gone.mp3", "status": "unavailable"},
    # Its tags are unknown too: it still counts once.
    {"relative": "Broken.flac", "status": "error", "metadata_state": "failed", "genre": None},
    {"relative": "Away.wav", "status": "unavailable"},
]


# A person deleted them: the last scan looked, and they were not there.
_GONE = [{"relative": f"Deleted.{kind}", "status": "unavailable"} for kind in ("mp3", "flac")]


def _library(base: Path, rows: list[dict[str, Any]]) -> SessionFactory:
    base.mkdir()
    engine = create_database(base / "library.sqlite3")
    add_root(engine, base / "Music")
    fine = {
        "genre": "Folk",
        "artwork_count": 1,
        "fingerprint_state": "ready",
        "identification_state": "identified",
        "audio_integrity_state": "pass",
    }
    songs = [{"relative": f"Song {number}.{kind}"} for number, kind in enumerate(("mp3", "flac"))]
    seed_rows(engine, base / "Music", [{**fine, **row} for row in (*songs, *rows)])
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE inventory_records SET audio_integrity_checked_at = :at"), {"at": _CHECKED}
        )
    return create_session_factory(engine)


def _shown(states: dict[str, ToolState]) -> dict[str, str]:
    now = datetime.now(UTC)
    badges = {key: row_facts(key, states[key], now).badge for key in _LEFT}
    return {key: badge.text for key, badge in badges.items() if badge is not None}


@pytest.mark.parametrize("translated", [False, True])
def test_no_row_says_ok_while_files_were_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, translated: bool
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_words.viewing_draft", lambda: translated)
    whole, partly = _library(tmp_path / "a", []), _library(tmp_path / "b", _MISSING)
    for factory in (whole, partly):
        run_checkup(factory)
    clear = _shown(read_tool_states(whole))
    assert clear.keys() == _LEFT.keys()
    assert all(text.startswith("OK") for text in clear.values()), clear
    states = read_tool_states(partly)
    assert _shown(states) == {key: f"{left} not checked" for key, left in _LEFT.items()}
    for key, left in _LEFT.items():
        checked = check_now(states[key])
        assert checked is not None and not checked[1], key
        assert (checked[0].found, checked[0].unread, checked[0].clear) == (0, left, False), key


def test_a_file_that_a_person_deleted_is_no_open_question(tmp_path: Path) -> None:
    factory = _library(tmp_path / "a", _GONE)
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET error_message = :why WHERE status = 'unavailable'"),
            {"why": MISSING_FROM_SCAN_REASON},
        )
    run_checkup(factory)
    shown = _shown(read_tool_states(factory))
    assert shown.keys() == _LEFT.keys()
    assert all(said.startswith("OK") for said in shown.values()), shown


@pytest.mark.parametrize("translated", [False, True])
def test_the_integrity_row_counts_them_without_a_check_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, translated: bool
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_words.viewing_draft", lambda: translated)
    now = _CHECKED + timedelta(hours=2)
    state = read_tool_states(_library(tmp_path / "a", _MISSING), now=now)["integrity"]
    # The three rows have an earlier verdict: "checked" counts what has one.
    assert badge_words(state) == ("3 not checked", "5 tracks checked, none damaged.")
    assert row_facts("integrity", state, now).attention
    damaged = [*_MISSING, {"relative": "Bad.mp3", "audio_integrity_state": "fail"}]
    state = read_tool_states(_library(tmp_path / "b", damaged), now=now)["integrity"]
    assert badge_words(state)[0] == "1 damaged"
    state = read_tool_states(_library(tmp_path / "c", []), now=now)["integrity"]
    assert badge_words(state)[0] == "OK · 2 h ago"


@pytest.mark.parametrize("translated", [False, True])
def test_check_files_again_is_not_up_to_date_for_a_file_it_cannot_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, translated: bool
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_words.viewing_draft", lambda: translated)
    earlier = {"audio_integrity_version": "an-earlier-audit"}
    gone = [{**_MISSING[0], **earlier}]
    state = read_tool_states(_library(tmp_path / "a", gone))["integrity_recheck"]
    assert badge_words(state)[0] == "1 not checked" and state.state == "ready"
    assert "older version of the integrity audit" in state.tooltip
    both = [*gone, {"relative": "Old.mp3", **earlier}]
    state = read_tool_states(_library(tmp_path / "b", both))["integrity_recheck"]
    assert badge_words(state)[0] == "1 to check again"
    state = read_tool_states(_library(tmp_path / "c", _MISSING))["integrity_recheck"]
    assert badge_words(state)[0] == "Up to date"


def test_the_decode_row_counts_what_its_page_counts(library: Any) -> None:
    """Also after a decode check that finished later than the last check-up."""

    service, _music, files, _ = library
    factory = service.session_factory

    def row() -> str:
        badge = row_facts("decode_verify", read_tool_states(factory)["decode_verify"]).badge
        assert badge is not None
        return badge.text

    _store(service).put_many([_measured(files[0])])
    run_checkup(factory)
    assert row() == "2 never checked"
    _store(service).put_many([_measured(path) for path in files[1:3]])
    assert row() == "2 never checked"
    done = datetime.now(UTC).isoformat()
    with factory.begin() as session:
        runs = OperationRunRepository(session.connection())
        runs.insert(
            run_id="1" * 32,
            operation="library.decode_verify.audit",
            lane=None,
            status="running",
            transport="desktop",
            arguments={},
            items=[],
            owner=None,
            owner_process_id=None,
            now=done,
        )
        runs.update("1" * 32, status="completed", finished_at=done, now=done)
    assert row().startswith("OK")


def test_small_covers_counts_songs_whose_cover_nobody_read(tmp_path: Path) -> None:
    factory = _library(tmp_path / "a", _MISSING)
    record = CheckupRecord(1, ToolAuditRecord(_CHECKED, 0, "No small covers."))
    with factory.begin() as session:
        CheckupRepository(session).save("cover_only", record)
    checked = check_now(read_tool_states(factory)["cover_only"])
    assert checked is not None
    assert (checked[0].found, checked[0].unread, checked[0].never) == (0, 3, 2)


def test_the_check_up_keeps_the_number(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "saved.sqlite3"))
    record = CheckupRecord(1, ToolAuditRecord(_CHECKED, 0, "Nothing damaged.", unread=4))
    with factory.begin() as session:
        CheckupRepository(session).save("decode_verify", record)
    with factory() as session:
        saved = CheckupRepository(session).load(("decode_verify",))["decode_verify"]
    assert (saved.audit.unread, saved.audit.clear) == (4, False)
