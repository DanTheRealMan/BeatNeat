"""0.9.9: what the tools that repair written files say when something is not as planned.

A write that failed or stopped never reads like a result: how many files were not written and why
stand on the card. A plan that is no longer the one the list showed is left out. Without Undo no
file starts ticked, the question says so and has a box to tick, and so does the card. A paused
check continued in another folder reads that folder from its first file. Synthetic files only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui import test_v099a_release_ids as release_ids
from tests.ui import test_v099b_earlier_writes as written
from tests.ui import test_v099b_other_format as other_format
from tests.ui.test_v099b_earlier_writes import _credited_seed
from tests.ui.tool_pages import apply, folder_holds, idle, open_page
from tests.unit.automation import test_v0753_credits_repair as credits_library

from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.automation.isolated_writes import IsolatedMetadataWriter
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_catalog import CommentFramesTool, ContentMismatchTool, CreditsTool
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.whole_check_tool import write_problems

__all__ = ["_credited_seed"]

_NO_ROOM = "The backup folder has no room left."
_TOOLS = {
    "credits": (CreditsTool, written._Service, written._CREDITS, written._FERRY),
    "comments": (CommentFramesTool, written._Service, written._COMMENTS, written._COPIED),
}


def _card(page: ToolRunPage) -> list[str]:
    outcome = page._view.shell.outcome
    return [label.text() for label in outcome.findChildren(QLabel) if label.isVisible()]


# A failed or stopped write ------------------------------------------------------------------------


@pytest.mark.parametrize("tool", list(_TOOLS))
def test_a_write_that_changed_nothing_says_so_and_why(qtbot: Any, tool: str) -> None:
    adapter, fake, items, _row = _TOOLS[tool]
    left = [{"path": item["path"], "reason": "x"} for item in items if item["repairable"]]
    service = fake(
        items,
        written={
            "status": "failed",
            "message": _NO_ROOM,
            "files": [],
            "file_count": 0,
            "not_written": left,
            "undo": {"available": False, "operation_id": None},
        },
    )
    page, _specs = written._checked(qtbot, service, adapter())
    apply(qtbot, page)
    said = " ".join(_card(page))
    assert "Nothing was written." in said
    assert f"{len(left)} files were not written and stay as they were." in said
    assert _NO_ROOM in said
    assert page._view.shell.outcome.tone == "danger"
    assert "0 files" not in said


def test_a_write_that_stopped_says_how_many_files_it_did_not_get_to(qtbot: Any) -> None:
    service = written._Service(
        written._CREDITS,
        written={
            "status": "partial",
            "message": "The share went away.",
            "file_count": 1,
            "failed_count": 1,
            "failed_files": [{"path": "M:/one.mp3", "reason": "x", "message": "It is in use."}],
            "remaining_count": 40,
            "not_written": [{"path": "M:/two.mp3"}],
        },
    )
    page, _specs = written._checked(qtbot, service, CreditsTool())
    apply(qtbot, page)
    said = " ".join(_card(page))
    assert "Brought back the credits of 1 file." in said
    assert "40 files were not written and stay as they were." in said
    assert "The share went away." in said
    assert page._view.shell.outcome.tone == "danger"


def test_the_problems_name_the_first_failed_file_when_nothing_stopped_the_write() -> None:
    failed = [{"path": "M:/Music/01 Cinder.mp3", "message": "It is in use."}, {"path": "M:/b.mp3"}]
    said = write_problems({"file_count": 3, "failed_count": 2, "failed_files": failed})
    assert len(said) == 2 and said[1] == "01 Cinder.mp3: It is in use."
    assert write_problems({"file_count": 3, "failed_count": 0, "message": None}) == ()


def test_a_failed_release_id_write_says_so_and_offers_no_albums(qtbot: Any) -> None:
    class Service(release_ids._Service):
        def execute_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
            return {
                **super().execute_release_id_repair(**kwargs),
                "status": "failed",
                "message": _NO_ROOM,
                "file_count": 0,
                "files": [],
                "not_written": [{"path": str(path)} for path in kwargs["paths"]],
                "undo": {"available": False},
            }

    page, _specs = release_ids._checked(qtbot, Service(release_ids._ALL))
    apply(qtbot, page)
    said = " ".join(_card(page))
    assert "Nothing was written." in said and _NO_ROOM in said
    assert "Plex" not in said and page._applied.next_step is None


def test_a_backup_folder_without_room_reads_as_a_failure_on_a_written_library(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _credited_seed: None
) -> None:
    service, seeded, _original = credits_library._written(
        tmp_path, monkeypatch, journal=True, copy=False
    )

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise MetadataMutationError(_NO_ROOM)

    try:
        target = credits_library._current_target(service, seeded)
        before = target.read_bytes()
        page, _specs = written._checked(qtbot, service, CreditsTool())
        monkeypatch.setattr(IsolatedMetadataWriter, "write_isolating", fail)
        apply(qtbot, page)
        said = " ".join(_card(page))
        assert "Nothing was written." in said and _NO_ROOM in said
        assert target.read_bytes() == before
    finally:
        service.close()


# A plan that is not the one the list showed -------------------------------------------------------


def _changed_plan(service: Any, name: str, path: str) -> None:
    """From now on ``service`` plans one more change for ``path``."""

    plan = getattr(service, name)

    def answer(**kwargs: Any) -> dict[str, Any]:
        found = plan(**kwargs)
        for item in found["files"]:
            if Path(item["path"]) == Path(path):
                item["changes"] = [
                    *item["changes"],
                    {"field": "composer", "before": [], "after": ["Someone Else"]},
                ]
        return found

    setattr(service, name, answer)


def test_a_file_that_would_change_in_another_way_now_is_left_out(qtbot: Any) -> None:
    service = written._Service(written._CREDITS)
    page, specs = written._checked(qtbot, service, CreditsTool())
    _changed_plan(service, "preview_credits_repair", written._FERRY["path"])
    apply(qtbot, page)
    [spec] = specs
    assert spec.title == "Repair 1 file"
    assert spec.problems[0] == (
        "1 file would change in another way than the list shows, so it is left out. Check again."
    )
    assert "Someone Else" not in {row.after for row in spec.rows}
    [asked] = service.called("execute")
    assert asked["paths"] == [Path(written._ORCHARD["path"])]


def test_nothing_is_asked_when_every_plan_changed(qtbot: Any) -> None:
    service = written._Service(written._COMMENTS)
    page, specs = written._checked(qtbot, service, CommentFramesTool())
    _changed_plan(service, "preview_comment_frames_repair", written._COPIED["path"])
    apply(qtbot, page, [written._COPIED["path"]])
    assert not specs and not service.called("execute")
    assert "another way than the list shows" in page.message_label.text()


def test_a_rename_to_another_name_than_the_list_shows_is_left_out(qtbot: Any) -> None:
    service = other_format._Service(other_format._ITEMS)
    page, specs = other_format._checked(qtbot, service)
    service.items = [
        {**item, "suggested_path": item["suggested_path"] + "x"}
        if item["path"] == other_format._AAC["path"]
        else item
        for item in service.items
    ]
    apply(qtbot, page)
    [spec] = specs
    assert spec.title == "Rename 1 file" and "another way than the list" in spec.problems[0]
    [asked] = service.called("execute")
    assert asked["paths"] == [Path(other_format._WEBM["path"])]


# Without Undo -------------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", list(_TOOLS))
def test_without_undo_no_file_starts_ticked_and_the_question_and_card_say_so(
    qtbot: Any, tool: str
) -> None:
    adapter, fake, items, row = _TOOLS[tool]
    service = fake(items, undoable=False)
    page, specs = written._checked(qtbot, service, adapter())
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    assert "can't be undone" in page._view.shell.summary.note_label.text()
    apply(qtbot, page, [row["path"]])
    [spec] = specs
    assert spec.no_undo is True and spec.required_acknowledgement
    assert "cannot be undone" in spec.reversibility
    assert "Undo needs" not in spec.summary and "only while it writes" in spec.summary
    assert "There is no Undo" in " ".join(_card(page))


def test_with_undo_the_files_start_ticked_and_nothing_extra_is_asked(qtbot: Any) -> None:
    page, specs = written._checked(qtbot, written._Service(written._CREDITS), CreditsTool())
    assert len(page.checked_rows()) == 2
    apply(qtbot, page)
    assert not specs[0].no_undo and not specs[0].required_acknowledgement


def test_release_ids_without_undo_wait_for_a_tick(qtbot: Any) -> None:
    class Service(release_ids._Service):
        def audit_release_ids(self, **kwargs: Any) -> dict[str, Any]:
            return {**super().audit_release_ids(**kwargs), "undo": {"available": False}}

    page, _specs = release_ids._checked(qtbot, Service(release_ids._ALL))
    assert not page.checked_rows()
    assert "can't be undone" in page._view.shell.summary.note_label.text()


# A paused check in another folder -----------------------------------------------------------------


def _pause(qtbot: Any, page: ToolRunPage, service: Any, folder: str) -> None:
    page.set_filter_values({"folder": folder})
    page.audit_button.click()
    qtbot.waitUntil(lambda: bool(service.called("audit")))
    page.pause_button.click()
    idle(qtbot, page)


def _not_offered(page: ToolRunPage) -> None:
    """In another folder the page offers neither Continue nor Apply, only a new check."""

    line = page._view.shell.run_line
    assert not line.continue_button.isEnabled() and not page.apply_button.isEnabled()
    assert page.audit_button.isEnabled()


@pytest.mark.parametrize("tool", ["credits", "release_ids"])
def test_a_check_paused_in_one_folder_never_vouches_for_another(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """The adapter itself: whatever a page asks, a place in A is no place in B."""

    if tool == "credits":
        service: Any = written._Service(written._CREDITS, stop_at=3)
        adapter: Any = CreditsTool()
    else:
        service, adapter = release_ids._Service(release_ids._ALL, stop_at=2), ReleaseIdsTool()
    folder_holds(monkeypatch, *(item["path"] for item in service.items))
    page, _specs = open_page(qtbot, service, adapter)
    _pause(qtbot, page, service, "M:/Music/A")
    place = page.audit_run.resume_offset
    assert place
    service.stop_at = 0
    page.set_filter_values({"folder": "M:/Music/B"})
    _not_offered(page)

    def read(folder: str) -> Any:
        return adapter.audit(
            service, lambda *_said: None, lambda: False, offset=place, query={"folder": folder}
        )

    outcome = read("M:/Music/B")
    assert service.called("audit")[-1]["known_scope"] == str(Path("M:/Music/A"))
    assert len(outcome.rows) == outcome.read == outcome.total == len(service.items)
    assert adapter.continue_replaces is True


def test_a_format_check_paused_in_one_folder_starts_over_in_another(qtbot: Any) -> None:
    service = other_format._Service(other_format._ITEMS, pause_at=40)
    page, _specs = open_page(qtbot, service, ContentMismatchTool())
    _pause(qtbot, page, service, "M:/Music/A")
    # Its place names the folder (the operation compares it), and Continue replaces the list.
    assert page.adapter.continue_replaces is True
    page.set_filter_values({"folder": "M:/Music/B"})
    _not_offered(page)


def test_after_a_repair_of_all_a_paused_check_found_the_rest_is_not_called_right(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.9.10: a check of a folder that ended says how each of its files came out.
    checks: list[tuple[Any, Any, str, str, str]] = [
        (
            written._Service([written._ORCHARD, *[written._RIGHT] * 4], stop_at=2),
            CreditsTool(),
            written._ORCHARD["path"],
            "Nothing found so far",
            "4 files checked: 4 are right.",
        ),
        (
            other_format._Service([other_format._AAC, other_format._TAKEN], pause_at=40),
            ContentMismatchTool(),
            other_format._AAC["path"],
            "Nothing found so far · 1 could not be read",
            "1 file checked: 1 can't be put right here.",
        ),
    ]
    for service, adapter, found, so_far, ended in checks:
        folder_holds(monkeypatch, *(item["path"] for item in service.items))
        page, _specs = open_page(qtbot, service, adapter)
        _pause(qtbot, page, service, "M:/Music/A")
        page.set_checked([found])
        page.apply_button.click()
        idle(qtbot, page, lambda service=service: bool(service.called("execute")))
        heading = page._view.shell.summary.headline_label
        assert heading.text() == so_far
        service.stop_at = service.pause_at = 0
        service.items = service.items[1:]  # the repaired file is right now
        folder_holds(monkeypatch, *(item["path"] for item in service.items))
        page.audit_button.click()
        idle(qtbot, page, lambda heading=heading, so_far=so_far: heading.text() != so_far)
        assert heading.text() == ended


def test_a_check_goes_on_in_the_same_folder_and_adds_what_it_finds(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, *(item["path"] for item in written._CREDITS))
    service = written._Service(written._CREDITS, stop_at=3)
    page, _specs = open_page(qtbot, service, CreditsTool())
    _pause(qtbot, page, service, "M:/Music/A")
    page.continue_audit()
    idle(qtbot, page, lambda: len(page.rows) == len(written._CREDITS))
    assert service.called("audit")[1]["offset"] == 3
    assert page.adapter.continue_replaces is False
