"""0.8.37 (part SC, U-01): Compare copies runs as a large, long-lived build in the desktop.

Its library read (every file, the look-alike groups and whole albums, kept for later pages) made
automatic full collections on the comparison's worker, each holding the interpreter lock 0.6-1.2 s
at 300,000 tracks while the window waited. The desktop's comparisons (the Duplicates workspace and
the Duplicate copies tool, on Tools' five-step page since part RD2 retired its window) run inside
``gui_thread_priority.long_lived_build`` as the Tools audits do, with automatic full collections
paused during the build.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from tests.ui import legacy_duplicate_tool as tool_adapters_duplicates
from tests.ui.test_v08xl_duplicates_refresh import _drive, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.ui import duplicates_controller
from beatneat.ui.main_window import MainWindow


def _recorder(entered: list[str]) -> Any:
    @contextmanager
    def recorded() -> Iterator[None]:
        entered.append("in")
        yield
        entered.append("out")

    return recorded


def test_the_workspace_comparison_is_a_long_lived_build(
    window: MainWindow,
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered: list[str] = []
    monkeypatch.setattr(duplicates_controller, "long_lived_build", _recorder(entered))
    service = _drive(window, qtbot, [_group()])
    assert any(name == "audit" for name, _options in service.calls)
    assert entered[:2] == ["in", "out"]


def test_the_duplicate_copies_tool_comparison_is_a_long_lived_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tool's page adapter (part RD2's ``DuplicateCopiesTool``, the former Compare copies
    window) compares inside the long-lived build, and leaves it before it builds its rows."""

    entered: list[str] = []
    monkeypatch.setattr(tool_adapters_duplicates, "long_lived_build", _recorder(entered))

    class Service:
        def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
            entered.append("audit")
            assert options["statuses"] == ["copies"]
            assert options["offset"] == 0
            return {"items": [], "summary": {}, "offset": 0, "scanned": 0}

    outcome = tool_adapters_duplicates.DuplicateCopiesTool().audit(
        Service(),
        lambda *_args: None,
        lambda: False,
        offset=0,
        query={"statuses": ("copies",)},
    )
    assert outcome.rows == ()
    assert not outcome.cancelled
    assert entered == ["in", "audit", "out"]
