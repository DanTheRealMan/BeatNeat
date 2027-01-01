"""0.9.9: no tool says that all is well of something that nobody checked.

One table over every registered tool and every check of the Library check-up, times the ways a check
can say too much: some files could not be read, some were never checked, only a part was checked,
and there is nothing to check. It follows the answer from the page to the saved result, the row in
Tools, the badge of its group, the check-up's page and the line on Home. Synthetic files only.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.ui.test_v099_honest_a import _check, _tools
from tests.ui.test_v099_rows_left_open import _MISSING, _library
from tests.ui.test_v099c_library_checkup import _Page
from tests.ui.tool_stand_in import StandIn
from tests.unit.application.library_analytics_support import seed_rows

from beatneat.application.library_checkup import (
    CHECKUP_TOOLS,
    PLEX_CHECKUP_TOOLS,
    WHOLE_CHECKUP_TOOLS,
    read_checkup_run_overview,
    read_checkup_summary,
    run_checkup,
)
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.automation.checkup_operations import DEEP_AUDITS, run_deep_checkup
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.domain.cover_facts import FACTS_VERSION
from beatneat.ui import tools_workspace as tools_module
from beatneat.ui.tool_catalog import ADAPTERS, TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.tool_model import AuditOutcome
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tools_list import RowFacts, group_badge, row_facts
from beatneat.ui.tools_workspace import ToolsWorkspace

_PLEX = UserSettings(plex_enabled=True)
_NEW = {
    "relative": "New.mp3",
    "fingerprint_state": "pending",
    "identification_state": "pending",
    "audio_integrity_state": "not_checked",
}
_NEW_FLAC = {**_NEW, "relative": "New.flac"}


def _read_covers(factory: SessionFactory) -> None:
    """Cover facts for every song that is there, but not for a new one."""

    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
                "facts_version, status, source, read_at) SELECT id, size_bytes, modified_time_ns, "
                ":version, 'no_picture', 'read', '2026-12-24T09:00:00.000000+00:00' "
                "FROM inventory_records WHERE status = 'ok' AND filename NOT LIKE 'New%'"
            ),
            {"version": FACTS_VERSION},
        )


def _rows(states: Mapping[str, ToolState]) -> dict[str, RowFacts]:
    now = datetime.now(UTC)
    return {key: row_facts(key, state, now) for key, state in states.items()}


def _groups(rows: Mapping[str, RowFacts]) -> dict[str, str]:
    """The badge of each group in Tools, by its look."""

    badges = {
        group.key: group_badge({tool.key: rows.get(tool.key, RowFacts()) for tool in group.tools})
        for group in TOOL_GROUPS
    }
    return {key: badge.style for key, badge in badges.items() if badge is not None}


def _says_ok(facts: RowFacts) -> bool:
    badge = facts.badge
    return facts.clear or (badge is not None and badge.text.startswith("OK"))


# From the page ----------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["all read", "some unread", "a part", "nothing to read"])
@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_the_list_says_of_a_tool_what_its_page_said(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, how: str
) -> None:
    tool = StandIn(ADAPTERS[key])
    if not on_new_page(tool):
        pytest.skip("this page keeps the older look and its own counts")
    monkeypatch.setitem(tools_module.ADAPTERS, key, tool)
    if key == "folder_art":  # the list of tools makes this one itself
        monkeypatch.setattr(ToolsWorkspace, "_folder_art_tool", lambda _self: tool)
    factory = _library(tmp_path / "a", [])
    if how == "nothing to read":
        with factory.begin() as session:
            session.execute(text("DELETE FROM inventory_records"))
    away = tool.row("away", selectable=False, unread=True, left_out="The drive was away.")
    read = {"all read": 240, "some unread": 240, "a part": 100, "nothing to read": 0}[how]
    tool.outcomes = [
        AuditOutcome(
            (away,) if how == "some unread" else (),
            "Nothing found",
            "",
            0,
            read=read,
            total=240 if how == "a part" else read,
            cancelled=how == "a part",
        )
    ]
    workspace = _tools(qtbot, factory)
    try:
        before = _rows(read_tool_states(factory)).get(key, RowFacts())
        workspace.open_tool(key)
        page = workspace.run_page
        for spec in tool.filters:
            if spec.kind == "cards":
                page.set_filter_values({spec.key: spec.choices[-1][1]})
        _check(qtbot, page)
        with factory() as session:
            saved = ToolAuditRepository(session).load_all().get(key)
        assert (saved is not None) == page.checked_whole
        assert saved is None or saved.clear == (how in {"all read", "nothing to read"})
        after = _rows(read_tool_states(factory)).get(key, RowFacts())
        if saved is None:
            assert how != "a part" or after == before
        elif how == "all read":
            assert _says_ok(after) and not after.attention
        else:
            assert not _says_ok(after), after
            assert after.attention == (how == "some unread")
        assert how == "all read" or page._view.shell.outcome.tone != "success"
    finally:
        workspace.shutdown()


# From the check-up ------------------------------------------------------------------------------

# How many of the two new songs each check has never looked at.
_NEVER = {
    "content_mismatch": 2,
    "cover_only": 2,
    "integrity": 2,
    "look_alikes": 2,
    "repair_files": 2,
    "research": 2,
}
# They check only what BeatNeat wrote, or the pictures in the folders.
_NOTHING_OF_THEIRS = {"comment_frames", "credits", "folder_art", "release_ids"}
# They count what a check found and say nothing of a song that is new to them.
_QUICK = {*_NEVER, "genres", "lossless"}


@pytest.mark.parametrize("how", ["all checked", "some unread", "never checked", "empty"])
def test_the_quick_check_up_says_ok_only_of_what_was_checked(
    qtbot: Any, tmp_path: Path, how: str
) -> None:
    more = {"some unread": _MISSING, "never checked": [_NEW, _NEW_FLAC]}.get(how, [])
    factory = _library(tmp_path / "a", more)
    if how == "empty":
        with factory.begin() as session:
            session.execute(text("DELETE FROM inventory_records"))
    _read_covers(factory)
    items = {item["tool"]: item for item in run_checkup(factory, settings=_PLEX)["items"]}
    states = read_tool_states(factory)
    rows = _rows(states)
    said = {key: item for key, item in items.items() if item["found"] is not None}
    ok = {key for key, facts in rows.items() if key in CHECKUP_TOOLS and _says_ok(facts)}
    if how == "empty":
        assert not said and not ok
    else:
        assert said.keys() >= _QUICK, said.keys()
        assert ok >= _QUICK or how != "all checked", ok
    for key, item in said.items():
        opened = item["unread"] + item["unsolved"] + item["never"]
        assert (key in ok) == (not item["found"] and not opened), (key, item, rows[key])
        if how == "never checked":
            assert item["never"] == _NEVER.get(key, 0), (key, item)
            badge = rows[key].badge
            assert (
                not item["never"]
                or item["found"]
                or (badge is not None and badge.text == f"{item['never']} never checked")
            )
    # The regrouped directory can contain a whole section covered by the quick check.
    from beatneat.application.library_checkup import covering_tools

    groups = _groups(rows)
    for group in TOOL_GROUPS:
        if groups.get(group.key) == "applied":
            offered = {tool.key for tool in group.tools}
            covered = covering_tools(
                offered, {key for key in offered if key in rows and rows[key].checked}
            )
            assert covered and all(key in said and rows[key].clear for key in covered), group.key
    view = _Page(qtbot)
    view.page.show_results(states, plex_enabled=True, overview=read_checkup_run_overview(factory))
    assert not view.page.all_good and not view.seen("toolsCheckupAllGood")
    assert not read_checkup_summary(factory, _PLEX).clear


def test_one_check_does_not_speak_for_the_library(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path / "a", [])
    run_checkup(factory, checks=["genres"])
    states = read_tool_states(factory)
    rows = _rows(states)
    assert _says_ok(rows["genres"]) and "applied" not in _groups(rows).values()
    view = _Page(qtbot)
    view.page.show_results(states, plex_enabled=True, overview=read_checkup_run_overview(factory))
    assert not view.page.all_good and not view.seen("toolsCheckupAllGood")
    summary = read_checkup_summary(factory, _PLEX)
    assert (summary.checks, summary.findings, summary.clear) == (1, 0, False)


@pytest.mark.parametrize("plex", [True, False])
def test_all_is_well_when_every_check_was_clear(qtbot: Any, tmp_path: Path, plex: bool) -> None:
    factory = _library(tmp_path / "a", [])
    _read_covers(factory)
    settings = UserSettings(plex_enabled=plex)
    run_checkup(factory, settings=settings)
    offered = [key for key in WHOLE_CHECKUP_TOOLS if plex or key not in PLEX_CHECKUP_TOOLS]
    assert not read_checkup_summary(factory, settings).clear
    done = datetime.now(UTC) + timedelta(seconds=1)

    def save(**facts: Any) -> None:
        with factory.begin() as session:
            for key in offered:
                if key != "backup_compare":
                    ToolAuditRepository(session).save(key, ToolAuditRecord(done, 0, "Fine."))
            if facts:
                record = ToolAuditRecord(done, 0, "Nothing here.", **facts)
                ToolAuditRepository(session).save("credits", record)

    def shown() -> tuple[bool, bool, bool]:
        states = read_tool_states(factory, now=done + timedelta(minutes=1))
        view = _Page(qtbot)
        view.page.show_results(
            states, plex_enabled=plex, overview=read_checkup_run_overview(factory)
        )
        good = view.page.all_good
        assert good == view.seen("toolsCheckupAllGood")
        return (
            good,
            read_checkup_summary(factory, settings).clear,
            _says_ok(_rows(states)["credits"]),
        )

    save()
    assert shown() == (True, True, True)
    # Each of them ends that promise: a file nobody read, one that stays wrong, an answer for a
    # part of the library (as an earlier version kept it) and a file that changed since.
    for facts in ({"unread": 1}, {"unsolved": 1}, {"whole": False}):
        save(**facts)
        assert shown() == (False, False, False), facts
    save()
    with factory.begin() as session:
        session.execute(
            text("UPDATE library_checkup_file_clock SET changed_at = :at"),
            {"at": (done + timedelta(seconds=1)).isoformat()},
        )
    assert shown() == (False, False, False)


@pytest.mark.parametrize("how", ["empty", "every file is away"])
def test_the_deep_check_says_ok_of_nothing_it_did_not_read(tmp_path: Path, how: str) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    factory = service.session_factory
    try:
        if how != "empty":
            service.add_root(tmp_path)
            seed_rows(service.engine, tmp_path, _MISSING)
        result = run_deep_checkup(service, service._settings())
        assert {item["tool"] for item in result["items"]} == set(DEEP_AUDITS)
        rows = _rows(read_tool_states(factory))
        ok = {key for key, facts in rows.items() if key in DEEP_AUDITS and _says_ok(facts)}
        # Nothing is wrong with files that BeatNeat never wrote, or in a folder without a picture.
        # An empty Library says nothing at all.
        assert ok == (_NOTHING_OF_THEIRS if how != "empty" else set()), ok
        assert "applied" not in _groups(rows).values()
        assert not read_checkup_summary(factory, service._settings()).clear
    finally:
        service.close()


def test_the_check_up_names_the_tools_that_need_plex() -> None:
    needs = {key for key in CHECKUP_TOOLS if TOOLS_BY_KEY[key].requires_plex}
    assert needs == PLEX_CHECKUP_TOOLS
