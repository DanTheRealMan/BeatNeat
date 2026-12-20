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
        "evidence": {"kind": "retained_backup"},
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
        assert queried == [["lost"]]
        assert saved == [("credits", 1, "1 file to look at, 1 repairable")]
        assert page.job.label == tool.name == "Credits"
        assert created == ["en"]
        assert "1 with credits lost (1 repairable)" in page.log.toPlainText()
        assert page.table.item(0, 1).text() == "Credits lost.mp3"
        assert page.table.item(0, 3).text() == words.COVERS_CREDIT_BACKUP()
        assert page.table.item(0, 5).text() == words.COVERS_CREDIT_LOST()
        row = page.checked_rows()[0]
        assert row.key == item["path"] and row.payload is item and item["status"] == "lost"


def test_secondary_read_action_renders_for_viewer_but_logs_supplied_evidence(qtbot: QtBot) -> None:
    class Tool(FakeTool):
        key = "missing_albums"
        actions = (ToolAction("read", "Read", "Read only"),)

        def run_action(self, service, key, rows, query):
            self.calls.append(key)
            return ActionOutcome(words.COVERS_CREDIT_LOST(), lines=("Credits lost {user}",))

    page = ToolRunPage(object)
    qtbot.addWidget(page)
    tool = Tool()
    with using_catalog(load_catalog("es")):
        page.open_tool(tool, last_audit=None)
        page.run_action("read")
        _wait_idle(qtbot, page)
        assert tool.calls == ["read"]
        assert page.log.toPlainText() == "Credits lost {user}"
        assert page.message_label.text() == words.COVERS_CREDIT_LOST()
