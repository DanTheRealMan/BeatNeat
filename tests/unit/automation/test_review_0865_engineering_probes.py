"""Review probes (0.8.65 Engineering part): the server restart fixture ends only the processes it
identified.

``tests/unit/automation/test_v08xo_server_restart._end_tree`` ended a started process and every
descendant "that started after it". A grandchild was accepted when it started after the *root*,
not after its own parent. Windows reuses process ids quickly: when the process that had an id
before the root's child got it started a process of its own and ended, that orphan still names
the id as its parent, started after the root, and was ended with the tree although the test never
started it (never end a process this program did not start).

Changed with the coordinator's word (bus 0171, option B): the fixture no longer walks parent ids
at all, so there is no ``_end_tree`` left to call. The root's child now comes from the report the
fake servers write (``marker.txt.who``), and the fixture's own ``_Started.end`` is run on it. The
point is kept, and widened by one process: an orphan whose parent id was reused for the root's
child is never ended, and neither is a process that reported nothing, even a real child of the
root. When nothing reported at all, only the root is ended: that is where the old fixture still
walked. A process table naming every one of them is offered, in case a walk ever returns.

Fakes only: the process table, the start times and kernel32's OpenProcess, TerminateProcess
and CloseHandle are replaced, and the ids are ones no process can have, so nothing is ended.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the fixture's Windows handles")


@pytest.mark.parametrize("child_reported", [True, False], ids=["reported", "nothing-reported"])
def test_probe_an_orphan_whose_parent_id_was_reused_is_never_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child_reported: bool
) -> None:
    from tests.unit.automation import test_v08xo_server_restart as restart_tests

    # Ids above any Windows hands out (a real call with them could open nothing).
    root, child, stranger, silent = 4_000_000_000, 4_000_000_004, 4_000_000_008, 4_000_000_012
    # The root (a launcher) starts at 1000. At 1100 an unrelated short-lived process that held
    # the id `child` starts `stranger` and ends; Windows then gives `child` to the root's own
    # child, which starts at 1200 and reports itself (or, the second time, dies before it can:
    # then only the root was identified). At 1300 the root starts `silent`, which never
    # reports. `stranger` still names `child` as its parent.
    started_at = {root: 1_000, stranger: 1_100, child: 1_200, silent: 1_300}
    parents = {root: 4, child: root, stranger: child, silent: root}
    report = tmp_path / "marker.txt.who"
    report.write_text(f"{child} {started_at[child]}\n" if child_reported else "", encoding="utf-8")
    ended: list[int] = []

    monkeypatch.setattr(restart_tests, "_parents", lambda: dict(parents), raising=False)
    monkeypatch.setattr(restart_tests, "_created", lambda pid: started_at.get(pid))
    monkeypatch.setattr(restart_tests, "_running", lambda _pid: True)
    kernel = restart_tests._KERNEL
    monkeypatch.setattr(kernel, "OpenProcess", lambda _access, _inherit, pid: pid)
    monkeypatch.setattr(kernel, "TerminateProcess", lambda handle, _code: ended.append(handle) or 1)
    monkeypatch.setattr(kernel, "CloseHandle", lambda _handle: 1)
    processes = restart_tests._Started(report)
    processes.append(root)

    processes.end()

    identified = [root, child] if child_reported else [root]
    assert sorted(ended) == sorted(identified), (
        f"ended {ended}: only {identified} were identified. {stranger} started before its "
        f"supposed parent {child} did, and {silent} never reported itself"
    )
