"""0.8.58: read-only tools show three steps. Tools that write show five.

A tool declares it (``writes = False`` on its adapter, ``ToolEntry.writes`` in the catalog), and
the Tools page, the Research page and the read-only windows take their steps from it. The
end-to-end runs of Research, Read cover facts, Full decode check and the Integrity audit stay in
their own tests (test_main_window, test_v08xaf_cover_facts, test_v0837rp_desktop), which also
check their steps. Synthetic fakes only: nothing touches a file.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame

from beatneat.automation.service import capability_effects
from beatneat.ui.media_servers_page import OVERVIEW, SERVERS, _make
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_run import (
    READ_ONLY_FOOTNOTE,
    READ_ONLY_STEP_NAMES,
    STEP_APPLY,
    STEP_AUDIT,
    STEP_CHOOSE,
    STEP_NAMES,
    STEP_RESULTS,
    STEP_REVIEW,
    STEP_RUN,
    WRITE_FOOTNOTE,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolRow,
    ToolRunPage,
    step_names,
    tool_writes,
)
from beatneat.ui.tools_list import ToolListRow
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The automation operations each read-only tool runs: none of them may change a media file.
READ_ONLY_OPERATIONS = {
    "research": ("library.identify", "library.deep_research"),
    "cover_facts": ("library.cover_facts.read", "library.cover_facts.start"),
    "integrity": ("library.integrity_audit",),
    # 0.8.63: Check files again saves today's integrity verdicts; no file changes.
    "integrity_recheck": ("library.integrity_recheck.run",),
    "changed_files": (
        "library.changed_files.preview",
        "library.changed_files.run",
        "library.changed_files.results",
    ),
    "decode_verify": ("library.decode_verify.audit", "library.decode_verify.findings"),
    "missing_albums": ("library.missing_albums.report",),
    # 0.8.61: its differences become Review proposals; no file changes.
    "musicbrainz_recheck": (
        "library.musicbrainz_recheck.start",
        "library.musicbrainz_recheck.status",
    ),
}


class CheckTool:
    """A read-only tool: it only audits; any write call fails the test."""

    key = "check"
    name = "Check tool"
    description = "Reads and lists what it finds."
    help_topic = "tools"
    columns = ("File", "Finding")
    why_column = "Why"
    noun = "file"
    cancellable = True
    writes = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def audit(
        self, service: Any, progress: Callable[[int, int, str], None], is_cancelled: Any
    ) -> AuditOutcome:
        self.calls.append("audit")
        self.started.set()
        self.release.wait(5)
        progress(2, 2, "reading")
        return AuditOutcome(
            rows=(
                ToolRow("a", ("a.mp3", "Damaged"), "A decoder error"),
                ToolRow("b", ("b.mp3", "Worth a look"), "Silence", needs_choice=True),
            ),
            headline="2 files worth a look",
            read_note="2 files read",
            found=2,
            lines=("Read 2 files",),
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        raise AssertionError("a read-only tool has no preview")

    def apply(self, service: Any, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        raise AssertionError("a read-only tool has no apply")

    def undo(self, service: Any, operation_id: str) -> str:
        raise AssertionError("a read-only tool has no undo")

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise AssertionError("a read-only tool has no undo")

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        raise AssertionError("a read-only tool has no choices")


class WriteTool(CheckTool):
    """A tool that writes: it keeps the five steps."""

    key = "write"
    name = "Write tool"
    writes = True

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        spec = WriteConfirmationSpec(
            title="Repair 1 file",
            summary="The file is repaired.",
            rows=(ChangeRow("a.mp3", "Audio", "damaged", "repaired"),),
            steps=("Back up.", "Write.", "Record."),
        )
        return PreviewOutcome(spec, len(rows), "Preview ready")


def _page(qtbot: Any) -> ToolRunPage:
    page = ToolRunPage(lambda: object(), confirm=lambda _parent, _spec: True)
    qtbot.addWidget(page)
    page.resize(1000, 700)
    page.show()
    return page


def _cards(page: ToolRunPage) -> list[QFrame]:
    QApplication.processEvents()
    return page.steps.findChildren(QFrame, "toolRunStepCard")


def _wait_idle(qtbot: Any, page: ToolRunPage) -> None:
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    QApplication.processEvents()


def test_a_read_only_tool_runs_in_three_steps_and_writes_nothing(qtbot: Any) -> None:
    tool = CheckTool()
    page = _page(qtbot)
    audited: list[tuple[str, int, str]] = []
    page.audited.connect(lambda key, found, headline: audited.append((key, found, headline)))
    page.open_tool(tool, last_audit=None)  # type: ignore[arg-type]

    # 1 Choose what to check: the same rail, three cards, none of them a write.
    assert page.steps.names == READ_ONLY_STEP_NAMES
    assert len(_cards(page)) == 3
    assert not any(card.property("writes") for card in _cards(page))
    assert page.steps.current == STEP_CHOOSE
    assert page.steps.accessibleDescription() == "Step 1 of 3: Choose what to check"
    assert page.audit_button.text() == "Run" and page.audit_button.property("kind") == "primary"
    for button in (
        page.preview_button,
        page.apply_button,
        page.undo_button,
        page.choose_button,
    ):
        assert not button.isVisibleTo(page)
    assert page.footnote.text() == READ_ONLY_FOOTNOTE
    assert page.selection_label.text() == "Choose what to check, then Run"
    assert page.headline_label.text() == "Not run yet in this session"

    # 2 Run.
    tool.release.clear()
    page.audit()
    assert tool.started.wait(5)
    assert page.steps.current == STEP_RUN
    tool.release.set()
    _wait_idle(qtbot, page)

    # 3 Results: what it found, without check boxes, and nothing to preview or apply.
    assert page.steps.current == STEP_RESULTS
    assert page.headline_label.text() == "2 files worth a look"
    assert page.note_label.text().startswith("Ran just now, read-only · 2 files read")
    assert page.table.rowCount() == 2
    assert page.table.isColumnHidden(0)
    assert not any(
        page.table.item(row, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable for row in range(2)
    )
    assert page.checked_rows() == []
    assert page.selection_label.text() == "2 results"
    assert page.audit_button.text() == "Run again"
    assert page.audit_button.property("kind") == "quiet"
    assert not page.preview_button.isVisibleTo(page)
    assert "Read 2 files" in page.log.toPlainText()
    page.preview()
    page.apply()
    assert tool.calls == ["audit"]
    assert audited == [("check", 2, "2 files worth a look")]


def test_a_writing_tool_keeps_its_five_steps_after_a_read_only_one(qtbot: Any) -> None:
    page = _page(qtbot)
    page.open_tool(CheckTool(), last_audit=None)  # type: ignore[arg-type]
    assert len(_cards(page)) == 3

    page.open_tool(WriteTool(), last_audit=None)  # type: ignore[arg-type]
    cards = _cards(page)
    assert page.steps.names == STEP_NAMES
    assert len(cards) == 5
    assert [index for index, card in enumerate(cards) if card.property("writes")] == [STEP_APPLY]
    assert page.steps.current == STEP_AUDIT
    assert page.audit_button.text() == "Audit"
    assert page.footnote.text() == WRITE_FOOTNOTE
    assert page.headline_label.text() == "Not audited yet in this session"
    page.audit()
    _wait_idle(qtbot, page)
    assert page.steps.current == STEP_REVIEW
    assert not page.table.isColumnHidden(0)
    # The row that needs a choice waits unchecked; the other is checked and previewable.
    assert [row.key for row in page.checked_rows()] == ["a"]
    assert page.preview_button.isVisibleTo(page)

    page.open_tool(CheckTool(), last_audit=None)  # type: ignore[arg-type]
    assert page.steps.names == READ_ONLY_STEP_NAMES
    assert len(_cards(page)) == 3


def test_the_declaration_chooses_the_steps_and_the_operations_match(qtbot: Any) -> None:
    """The catalog's read-only tools are Research, Read cover facts, the Integrity audit and the
    Full decode check; every tool on the shared page writes, as its adapter says."""

    read_only = {key for key, entry in TOOLS_BY_KEY.items() if not entry.writes}
    assert read_only == set(READ_ONLY_OPERATIONS)
    effects = capability_effects()
    for key, operations in READ_ONLY_OPERATIONS.items():
        assert tool_steps(key) == READ_ONLY_STEP_NAMES
        for operation in operations:
            assert operation in effects, operation
            assert "media" not in effects[operation], (key, operation, effects[operation])
    for key, entry in TOOLS_BY_KEY.items():
        if entry.writes:
            assert tool_steps(key) == STEP_NAMES
    # 0.9.9: Media servers opens at its Overview, which only reads. Its other tasks write.
    for key, adapter in ADAPTERS.items():
        if key != "media_servers":
            assert tool_writes(adapter) == TOOLS_BY_KEY[key].writes, key
    assert TOOLS_BY_KEY["media_servers"].writes
    tasks = [task.key for server in SERVERS for task in server.tasks]
    assert [task for task in tasks if not tool_writes(_make(task))] == [OVERVIEW]
    assert step_names(writes=True) == STEP_NAMES
    assert step_names(writes=False) == READ_ONLY_STEP_NAMES

    research = ToolListRow(TOOLS_BY_KEY["research"], lambda _key: None)
    qtbot.addWidget(research)
    assert [chip.text() for chip in research.chips] == ["Reads only"]
    artist_names = ToolListRow(TOOLS_BY_KEY["artist_names"], lambda _key: None)
    qtbot.addWidget(artist_names)
    # 0.9.9: it also merges the artists in Plex that the person confirms.
    assert [chip.text() for chip in artist_names.chips] == ["Changes files", "Changes Plex"]
