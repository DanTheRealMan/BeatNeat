"""The desktop check-up projects saved answers onto the same rows everywhere."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from beatneat.application.library_checkup import (
    CHECKUP_TOOLS,
    PLEX_CHECKUP_TOOLS,
    WHOLE_CHECKUP_TOOLS,
    CheckupRunOverview,
)
from beatneat.application.tool_states import BadgeFacts, ToolState
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tools_checkup import desktop_findings

NOW = datetime.now(UTC)
DONE = CheckupRunOverview(300_000, len(CHECKUP_TOOLS), NOW, 10, 0)


def saved(found=0, **options):
    return ToolState("applied", "Saved", audit=ToolAuditRecord(NOW, found, "", **options))


@pytest.mark.parametrize("plex", [False, True])
def test_every_check_keeps_its_destination_and_counts_once_even_when_unread(plex):
    for key in CHECKUP_TOOLS:
        for state in (saved(1), saved(unread=2), saved(unsolved=3)):
            facts = desktop_findings({key: state}, plex_enabled=plex)
            assert not facts.clear
            if key in PLEX_CHECKUP_TOOLS and not plex:
                assert not facts.lines
                continue
            (line,) = facts.lines
            assert (line.row, line.page) == (TOOL_PLACES[key].row, TOOL_PLACES[key].page)
            assert line.lead.key == key
            assert facts.summary().findings == 1
            assert facts.summary().largest_tool == key


def test_damage_and_missing_first_then_page_order_and_moved_tools_last():
    states = {
        key: saved(index)
        for index, key in enumerate(
            (
                "release_ids",
                "genres",
                "content_mismatch",
                "backup_compare",
                "integrity",
                "folder_art",
                "cover_facts",
                "look_alikes",
                "lossless",
                "audio_trim",
                "plex_artists",
                "decode_verify",
                "artist_names",
            ),
            1,
        )
    }
    states["release_ids"] = saved(999)
    states["cover_facts"] = saved(unread=2)
    facts = desktop_findings(states, plex_enabled=True, duplicates=5, approvals=4, overview=DONE)
    assert [line.row for line in facts.lines] == [
        "integrity",
        "decode_verify",
        "backup_compare",
        "folder_art",
        "artist_names",
        "genres",
        "content_mismatch",
        "sound_workshop",
        "duplicates",
        "plex_artists",
        "release_ids",
        "rolled_back_approvals",
    ]
    assert [p.key for p in facts.by_row["duplicates"].parts] == ["duplicates", "look_alikes"]
    assert [p.key for p in facts.by_row["folder_art"].parts] == ["cover_facts", "folder_art"]
    assert [p.key for p in facts.by_row["sound_workshop"].parts] == ["lossless", "audio_trim"]
    assert facts.summary().findings == len(facts.by_row) == 12
    assert facts.summary().largest_tool == "release_ids"
    assert facts.summary().largest_count == 999


@pytest.mark.parametrize("plex", [True, False])
def test_coverage_is_whole_current_and_complete_or_there_is_no_all_clear(plex):
    states = {key: saved() for key in WHOLE_CHECKUP_TOOLS if key != "backup_compare"}

    def read(states=states, overview=DONE, **extras):
        return desktop_findings(states, plex_enabled=plex, overview=overview, **extras)

    assert read().summary().clear
    assert not read(overview=None).clear
    assert not read(overview=replace(DONE, files_changed=1)).clear
    assert not read(approvals=None).clear
    assert not read(duplicates=None).clear
    assert not read(duplicates=1).clear
    assert not read(approvals=2).clear
    for key in states:
        incomplete = read({k: v for k, v in states.items() if k != key})
        assert incomplete.clear == (not plex and key in PLEX_CHECKUP_TOOLS)
    for state in (saved(whole=False), saved(never=1), replace(saved(), audit_stale=True)):
        result = read(states | {"genres": state})
        assert not result.clear and not result.lines
    assert not read(states | {"cover_only": replace(saved(), missing_covers=1)}).clear
    assert not read(states | {"integrity": ToolState("failed", "Failed")}).clear
    assert not read(states | {"genres": saved(unread=1)}).summary().clear


def test_live_damage_and_failed_run_without_a_saved_audit_survive():
    state = ToolState("blocked", "", badge=BadgeFacts("integrity", NOW, count=3))
    result = desktop_findings(
        {"integrity": state, "audio_trim": ToolState("failed", ""), "plex_sidecars": saved(4)},
        plex_enabled=True,
        tool_enabled=lambda key: key != "plex_sidecars",
    )
    assert list(result.by_row) == ["integrity", "sound_workshop"]
    assert result.by_row["integrity"].lead.count == 3
    assert result.by_row["sound_workshop"].lead.key == "audio_trim"


def test_home_uses_the_same_projected_lines_including_late_counts(qtbot):
    from beatneat.ui.tools_checkup import LibraryCheckup

    page = LibraryCheckup(lambda: None, lambda _key: None, later=True)
    qtbot.addWidget(page)
    seen = []
    host = SimpleNamespace(
        home=SimpleNamespace(set_checkup_summary=lambda **data: seen.append(data))
    )
    page.changed.connect(lambda: ShellWiring._show_home_findings(host, page.findings))
    page.show_results({"release_ids": saved(11), "look_alikes": saved(5)}, plex_enabled=False)
    page.set_duplicates(3)
    page.set_approvals(1)
    assert [value["findings"] for value in seen] == [2, 2, 3]
    assert all("11" in value["largest"] and not value["clear"] for value in seen)
    page.show_results({"integrity": saved(unread=2)}, plex_enabled=True, overview=DONE)
    assert seen[-1]["findings"] == 3 and not seen[-1]["clear"]


def test_home_does_not_hide_a_queue_before_the_first_library_check(qtbot):
    from beatneat.ui.tools_checkup import LibraryCheckup

    page = LibraryCheckup(lambda: None, lambda _key: None, later=True)
    qtbot.addWidget(page)
    page.show_results({}, plex_enabled=False)
    page.set_approvals(3)
    summaries = []
    host = SimpleNamespace(
        home=SimpleNamespace(set_checkup_summary=lambda **s: summaries.append(s))
    )
    ShellWiring._show_home_findings(host, page.findings)
    assert summaries[0]["findings"] == 1
    assert summaries[0]["checked_at"] is not None
    assert page.last_checked is None


def test_new_files_and_partial_checks_never_certify_the_library():
    complete = {key: saved() for key in WHOLE_CHECKUP_TOOLS}
    complete["cover_facts"] = replace(saved(), scope_tracks=300_001)
    result = desktop_findings(complete, plex_enabled=True, overview=DONE)
    assert not result.clear


def test_unread_integrity_without_a_formal_audit_is_not_reported_as_damage(qtbot):
    from beatneat.ui.tools_findings_card import _title

    state = ToolState("ready", "", badge=BadgeFacts("integrity", NOW, unread=4))
    result = desktop_findings({"integrity": state}, plex_enabled=True)
    text = _title(result.lines[0].lead)
    assert "4" in text and "damaged" not in text
