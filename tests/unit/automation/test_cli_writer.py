"""One-shot commands must not overlap startup recovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import WriterLease, live_holder_record, started_lease


@pytest.mark.parametrize("operation", ["review.apply.execute", "library.scan"])
def test_writer_claim_covers_invoke_and_is_released_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    called = []

    def invoke(service, name, arguments):
        lease = started_lease(service.engine)
        assert lease is not None and lease is service.writer_lease
        assert lease.held and lease._thread.is_alive()
        assert live_holder_record(paths.database_path).holder == lease.holder
        called.append(name)
        raise ValueError("synthetic refusal")

    monkeypatch.setattr(AutomationService, "invoke", invoke)
    assert main(["automation", "call", operation]) == 2
    assert called == [operation]
    assert live_holder_record(paths.database_path) is None


def test_another_writer_blocks_a_command_before_dispatch_but_keeps_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    paths.database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_database(paths.database_path)
    active = WriterLease(engine, kind="automation API server")
    calls = []

    def invoke(service, name, arguments):
        calls.append(name)
        assert started_lease(service.engine) is None
        return {}

    monkeypatch.setattr(AutomationService, "invoke", invoke)
    try:
        assert active.start()
        assert main(["automation", "call", "review.apply.execute"]) == 2
        message = capsys.readouterr().err
        # The person reads the program's name, not the stored kind.
        assert "background server (process" in message and active.kind not in message
        assert "automation runs submit" in message
        assert not calls
        assert main(["automation", "call", "library.inventory.list"]) == 0
        assert calls == ["library.inventory.list"]
        assert active.renew()
    finally:
        active.stop()
        engine.dispose()
