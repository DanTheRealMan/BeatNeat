"""Claude's second file-safety review of the server-owned Review (0.8.67): the real window beside
the real automation server, with a fault placed at one step of the server's work."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import tests.ui.test_v0865_owner_writer as owner
from tests.ui.test_v0865_owner_writer import (  # noqa: F401
    OwnerSetup,
    automation_server,
    confirmed,
    library,
)
from tests.ui.test_v0865_review_saved_covers import _row_of, _select

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.ui import job_choices
from beatneat.ui.main_window import MainWindow

pytestmark = [pytest.mark.allow_loopback, pytest.mark.timeout(240)]

# The child runs this worktree's code, holds where a ``hold-<name>`` file says so and keeps its
# token and connection files inside the sandbox.
_PREFIX = """
import sys
sys.path.insert(0, {source!r})
"""
_FAULT = """
import time
from beatneat.automation import access
assert str(access.default_token_directory()).startswith(str(root)), access.default_token_directory()
def hold(name):
    (root / ("at-" + name)).write_text("x")
    while (root / ("hold-" + name)).exists():
        time.sleep(0.02)
{fault}
raise SystemExit(main("""


@contextmanager
def faulty_server(
    library: OwnerSetup,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> Iterator[OwnerSetup]:
    source = str(owner.REPOSITORY / "src")
    script = _PREFIX.format(source=source) + owner._SERVER.replace(
        "raise SystemExit(main(", _FAULT.format(fault=fault)
    )
    monkeypatch.setattr(owner, "_SERVER", script)
    with automation_server(library) as active:
        yield active


def say(title: str, value: object) -> None:
    print(f"== {title}: {json.dumps(value, default=str, indent=1)}", flush=True)


def wait_for(library: OwnerSetup, done: Callable[[], bool], seconds: int = 30) -> None:  # noqa: F811
    library.qtbot.waitUntil(done, timeout=seconds * 1000)


def words(window: MainWindow) -> str:
    return window.review_page.review_action_status.text()


_HOLD_RUN = """
from beatneat.automation import runs
real_execute = runs.OperationRunManager._execute
def held(self, state, browser_apply=None):
    if state.transport == "desktop_review":
        hold("admitted")
    return real_execute(self, state, browser_apply)
runs.OperationRunManager._execute = held
"""


@pytest.mark.parametrize(
    "library", [{"query_summary": ORIGINAL_ALBUM_VERIFICATION_MARKER}], indirect=True
)
@pytest.mark.usefixtures("confirmed")
def test_approve_all_cancelled_on_the_server_says_so_and_frees_review(
    library: OwnerSetup,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approve all offers Cancel while it waits its turn: the window says it was cancelled and
    takes the next action."""

    root = library.seeded.root
    monkeypatch.setattr(job_choices, "_cancel_answer", lambda *_a: True)
    with faulty_server(library, monkeypatch, _HOLD_RUN), library.desktop() as window:
        (root / "hold-admitted").touch()
        changes = window.review_apply_controller._server_changes()
        line = window.review_page.review_progress
        window.review_approvals_controller.approve_all_proposals()
        wait_for(library, (root / "at-admitted").is_file)
        wait_for(library, lambda: not line.cancel_button.isHidden())
        line.cancel()
        library.qtbot.wait(1500)
        (root / "hold-admitted").unlink()
        wait_for(library, lambda: not changes._task.busy)
        library.qtbot.wait(300)
        say("window", [words(window), changes.busy(), line.busy])
        assert library.approval() is None
        assert not changes.busy() and not line.busy, words(window)
        assert "cancelled" in words(window).casefold(), words(window)


@pytest.mark.parametrize("library", [{"second": True}], indirect=True)
def test_a_bulk_apply_the_server_cannot_preview_names_the_file_and_the_reason(
    library: OwnerSetup,  # noqa: F811
    confirmed: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One song of the selection was moved away. The window that writes itself names it; the
    server's refusal of the preview reaches the person as a code."""

    path = library.seeded.source_path
    assert library.second is not None
    other = library.second[0]
    with faulty_server(library, monkeypatch, ""), library.desktop() as window:
        library.operation(
            "review.approve", path=str(path), candidate_id=library.seeded.candidate_id
        )
        window.review_queue_controller.reload_review_queue()
        wait_for(library, lambda: window.review_page.review_model.rowCount() >= 2)
        library.qtbot.wait(800)
        path.rename(path.with_name("Moved away.mp3"))
        _select(window, (_row_of(window, path), _row_of(window, other)))
        library.qtbot.wait(700)
        window.review_apply_controller.apply_review_selection()
        library.qtbot.wait(300)
        wait_for(library, lambda: not window.review_apply_controller.busy())
        library.qtbot.wait(200)
        said = f"{words(window)} {window.review_page.review_action_status.toolTip()}"
        assert not confirmed
        assert "HTTP" not in said, said
        assert path.name in said, said
