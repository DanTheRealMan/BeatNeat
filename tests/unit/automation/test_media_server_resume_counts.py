"""Continue keeps the results of earlier lines without sending them again."""

from types import SimpleNamespace

import pytest

from beatneat.application.kodi_follow_up import KodiFollowUp
from beatneat.automation.media_server_programs import MediaServerPrograms


def _events() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(event_type=f"ENTRY_{state}", details={"n": i})
        for i, state in enumerate(("APPLIED", "REFUSED", "FAILED"))
    ]


def test_kodi_counts_each_finished_line_on_continue() -> None:
    engine = SimpleNamespace(journal=SimpleNamespace(append=lambda *args: None))
    result = KodiFollowUp._run_one(
        engine,
        SimpleNamespace(scope="music", label="Kodi"),
        None,
        None,
        SimpleNamespace(entry_id="changes"),
        _events(),
        [{"n": i} for i in range(3)],
        is_cancelled=None,
        progress=None,
    )
    assert result["status"] == "partial"
    assert result["applied"] == result["failed"] == result["refused"] == 1
    assert result["done_count"] == 3


@pytest.mark.parametrize("another", [True, False])
def test_continue_remembers_failed_lines_in_a_closed_server_batch(
    monkeypatch: pytest.MonkeyPatch, another: bool
) -> None:
    closed = SimpleNamespace(entry_id="earlier", state="COMPLETED", outcome={})
    journal = SimpleNamespace(confirmed_entries=lambda _: [closed], events=lambda _: _events())
    server = SimpleNamespace(
        follow_up=SimpleNamespace(journal=journal),
        send_waiting=lambda *a, **kw: {"status": "completed", "done_count": 1},
    )
    programs = MediaServerPrograms(server, server)
    monkeypatch.setattr(programs, "_owners", lambda _: {"kodi": 1} if another else {})
    result = programs.send("confirmation", continuing=True)
    assert result["status"] == "partial"
    assert result["done_count"] == 3 + int(another)
