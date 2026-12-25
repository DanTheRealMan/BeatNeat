"""0.9.9: the page promises only the Undo there is.

A tool can hold changes with and without an Undo, and "Database history only" keeps no backup.
The chip in the header and the rail follow what the chosen chip lists. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, audit, idle, open_page

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.tool_model import AuditOutcome, ToolFilter, ToolRow
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_server_service import ToolServerService, undo_with_backups
from beatneat.ui.tool_steps import PAGE_DONE


def _undo(page: ToolRunPage) -> str:
    """What the header's chip says of Undo; the rail has to agree."""

    assert page._view is not None
    chip = page._view.shell.header.touches.chips[-1]
    same = {
        "Undo keeps backups": "Undo here and in Activity",
        "Can be undone": "Undo on this page",
        "No Undo": "No Undo",
        "Undo for some": "Undo for some",
    }
    assert page.steps.fact(PAGE_DONE) == same[chip.text()]
    assert chip.toolTip()
    return chip.text()


class _Mixed(_LabelTool):
    """Synthetic: it repairs items, with an Undo on its page, and merges some without any."""

    key = "example_mixed"
    touches = ("plex", "undo_here")
    filters = (
        ToolFilter(
            "kind",
            "Show",
            kind="chips",
            choices=(("All", ""), ("To repair", "repair"), ("To merge", "merge")),
            match=lambda row, value: row.payload == value,
        ),
    )

    def audit(
        self, service: _Service, progress: Any, is_cancelled: Callable[[], bool], *, query: Any
    ) -> AuditOutcome:
        rows = [
            ToolRow(f"{kind} {number}", (kind, ""), "", payload=kind)
            for kind in ("repair", "merge")
            for number in range(2)
        ]
        # What stays as it is needs no Undo and says nothing about it.
        rows.append(ToolRow("held", ("held", ""), "", selectable=False, payload="repair"))
        return AuditOutcome(tuple(rows), "4 to change", "4 read", 4)

    def undo_kind(self, row: ToolRow) -> str | None:
        return "no_undo" if row.payload == "merge" else None


def test_the_undo_words_follow_the_chosen_chip(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _Mixed())
    assert _undo(page) == "Can be undone", "what the tool declares, before anything is listed"
    audit(qtbot, page, 5)
    assert _undo(page) == "Undo for some"
    page.set_filter_values({"kind": "merge"})
    assert _undo(page) == "No Undo"
    page.set_filter_values({"kind": "repair"})
    assert _undo(page) == "Can be undone"


class _Halves(_Mixed):
    """Synthetic: a merge also changes files. The files have an Undo, the merge has none."""

    def undo_kind(self, row: ToolRow) -> str | None:
        return "some_undo" if row.payload == "merge" else None


def test_a_change_with_half_an_undo_is_neither_undoable_nor_without_undo(qtbot: Any) -> None:
    page, specs = open_page(qtbot, _Service(), _Halves())
    audit(qtbot, page, 5)
    # Only what can be taken back whole starts with a tick.
    assert [row.key for row in page.checked_rows()] == ["repair 0", "repair 1"]
    assert _undo(page) == "Undo for some"
    page.set_filter_values({"kind": "merge"})
    assert _undo(page) == "Undo for some" and page.checked_rows() == []
    page.set_filter_values({"kind": "repair"})
    assert _undo(page) == "Can be undone"
    page.set_filter_values({"kind": ""})
    apply(qtbot, page, ["repair 0"])
    assert not specs[-1].no_undo
    apply(qtbot, page, ["repair 1", "merge 0"])
    assert specs[-1].no_undo
    assert specs[-1].reversibility == "Undo can take back only a part of these changes."


def test_the_question_says_which_half_in_the_tool_s_words(qtbot: Any) -> None:
    said = "Undo takes back the files, not the merge in Plex."

    class _Says(_Halves):
        def preview(self, *args: Any, **kwargs: Any) -> Any:
            plan = super().preview(*args, **kwargs)
            return replace(plan, spec=replace(plan.spec, reversibility=said))

    page, specs = open_page(qtbot, _Service(), _Says())
    audit(qtbot, page, 5)
    apply(qtbot, page, ["merge 1"])
    assert (specs[-1].no_undo, specs[-1].reversibility) == (True, said)


def test_the_hint_beside_undo_is_about_the_write_it_takes_back(qtbot: Any) -> None:
    class _Kinds(_Mixed):
        touches = ("files", "undo")

        def undo_kind(self, row: ToolRow) -> str | None:
            return "undo_here" if row.payload == "merge" else None

    page, _specs = open_page(qtbot, _Service(), _Kinds())
    audit(qtbot, page, 5)
    assert page._view is not None
    hint = page._view.shell.bar.done.hint_label
    apply(qtbot, page, ["repair 0"])
    assert hint.text() == "Undo is also in Activity."
    apply(qtbot, page, ["merge 0"])
    page.set_filter_values({"kind": "repair"})
    assert hint.text() == "Undo is only on this page."


class _Files(_LabelTool):
    """Synthetic: what Undo it has depends on a setting."""

    key = "example_files"

    def read_undo(self, service: Any) -> str:
        service.calls.append("undo?")
        return str(service.kept)


def test_a_tool_can_read_whether_it_keeps_backups_before_its_first_check(qtbot: Any) -> None:
    service = _Service()
    service.kept = "no_undo"  # type: ignore[attr-defined]
    page, _specs = open_page(qtbot, service, _Files())
    qtbot.waitUntil(lambda: _undo(page) == "No Undo")
    # The person switches full backups on: the page reads it again when it shows and checks.
    service.kept = "undo"  # type: ignore[attr-defined]
    page.hide()
    page.show()
    qtbot.waitUntil(lambda: _undo(page) == "Undo keeps backups")
    service.kept = "no_undo"  # type: ignore[attr-defined]
    page.audit_button.click()
    idle(qtbot, page, lambda: _undo(page) == "No Undo")


def test_a_setting_that_cannot_be_read_leaves_the_tool_s_own_words(qtbot: Any) -> None:
    class _Broken(_Files):
        def read_undo(self, service: Any) -> str:
            service.calls.append("undo?")
            raise RuntimeError("away")

    service = _Service()
    page, _specs = open_page(qtbot, service, _Broken())
    qtbot.waitUntil(lambda: "undo?" in service.calls)
    audit(qtbot, page, 5)
    assert _undo(page) == "Undo keeps backups"
    assert not page.message_label.isVisible()


@pytest.mark.parametrize(
    ("strategy", "kind"), [("full_file", "undo"), ("database_history", "no_undo")]
)
@pytest.mark.parametrize("through_the_server", [False, True])
def test_the_backup_setting_decides_for_a_tool_that_follows_it(
    tmp_path: Path, strategy: Any, kind: str, through_the_server: bool
) -> None:
    database = tmp_path / "app.sqlite3"
    sessions = create_session_factory(create_database(database))
    with sessions.begin() as session:
        UserSettingsRepository(session).save(UserSettings(backup_strategy=strategy))
    service: Any = SimpleNamespace(session_factory=sessions)
    if through_the_server:
        service = ToolServerService(service, SimpleNamespace())  # type: ignore[arg-type]
    assert undo_with_backups(service) == kind
    assert undo_with_backups(object()) == "undo", "unknown: the tool's own words stay"
