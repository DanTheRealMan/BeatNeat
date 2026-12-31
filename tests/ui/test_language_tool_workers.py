"""A Tools worker renders for its viewer without translating the underlying record."""

from types import SimpleNamespace

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import FakeTool, _wait_idle

from beatneat.messages import current_catalog, load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.tool_catalog import CreditsTool
from beatneat.ui.tool_run import ActionOutcome, ToolAction, ToolRunPage


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_credits_worker_localizes_cells_only(qtbot: QtBot, language: str) -> None:
    item = {
        "path": "Credits lost.mp3",
        "status": "lost",
        "repairable": True,
        "evidence": {"kind": "retained_backup", "occurred_at": "2026-03-12T18:00:00+00:00"},
        "planned": {"changes": [{"field": "publisher", "before": [], "after": ["Credits lost"]}]},
    }
    queried = []

    def audit(**kwargs):
        queried.append(kwargs["statuses"])
        return {
            "items": [item],
            "scanned": 1,
            "written_files_total": 1,
            "summary": {"by_status": {"lost": 1}, "repairable": 1},
        }

    service = SimpleNamespace(audit_credits=audit)
    created = []

    def factory():
        created.append(current_catalog().language)
        return service

    page = ToolRunPage(factory)
    qtbot.addWidget(page)
    saved = []
    page.audited.connect(lambda *args: saved.append(args))
    with using_catalog(load_catalog(language)):
        tool = CreditsTool()
        page.open_tool(tool, last_audit=None)
        page.audit()
        _wait_idle(qtbot, page)
        assert "lost" in queried[0]
        assert saved == [("credits", 1, "1 file to repair")]
        assert page.job.label == tool.name == "Credits"
        # The check, its scope and its kind of Undo are read by workers, always in English.
        assert created and set(created) == {"en"}
        assert page.table.item(0, 1).text() == "Credits lost.mp3"
        label = words.COVERS_CREDIT_LABEL()
        assert page.table.item(0, 2).text() == label[:1].upper() + label[1:]
        [(name, change)] = tool.why(page.rows[0]).changes
        assert name == label[:1].upper() + label[1:] and change.after == "Credits lost"
        row = page.checked_rows()[0]
        assert row.key == item["path"] and row.payload is item and item["status"] == "lost"


def test_secondary_read_action_renders_for_viewer_but_logs_supplied_evidence(qtbot: QtBot) -> None:
    class Tool(FakeTool):
        key = "missing_albums"
        actions = (ToolAction("read", "Read", "Read only"),)

        def run_action(self, service, key, rows, query):
            self.calls.append(key)
            return ActionOutcome(words.FOLDER_ART_WAIT_READ(), lines=("Credits lost {user}",))

    page = ToolRunPage(object)
    qtbot.addWidget(page)
    tool = Tool()
    with using_catalog(load_catalog("es")):
        page.open_tool(tool, last_audit=None)
        page.run_action("read")
        _wait_idle(qtbot, page)
        assert tool.calls == ["read"]
        assert page.log.toPlainText() == "Credits lost {user}"
        assert page.message_label.text() == words.FOLDER_ART_WAIT_READ()
