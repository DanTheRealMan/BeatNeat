"""Read-only recording checks protect the preview without changing its authority."""

from __future__ import annotations

import asyncio
from contextlib import closing

import pytest
from mcp import Client
from mutagen.id3 import ID3, TIT2
from sqlalchemy import event
from tests.unit.automation.test_review_album_mode import album as album
from tests.unit.automation.test_v092_reader_previews import Album, _prepare
from tests.unit.automation.test_v092_review_recording import (
    _OTHER,
    _PRINT,
    _row,
    _sound,
    _touch,
)
from tests.unit.automation.test_v092_review_recording import approved as approved
from tests.unit.automation.test_v092_writer_recording import _cover, _legacy_cover, _outside_edit

from beatneat.application.review_recording import recheck_confirmed_recordings
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.pipeline import FingerprintState

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]


def _pending(album, tmp_path):
    service, (first, *_), _ = album
    arguments = _prepare(album, tmp_path)
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, _row(service, first).id)
        assert row is not None
        row.fingerprint_state = FingerprintState.READY.value
        row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
    _outside_edit(first)
    before = first.read_bytes()
    with pytest.raises(ValueError, match="changed since the last scan"):
        _cover(service, first, tmp_path, "blue")
    assert first.read_bytes() == before
    # A reader can still encounter an outstanding check saved before that guard.
    _legacy_cover(service, first, tmp_path, "blue")
    assert _row(service, first).recording_check_pending
    arguments["review.album.apply.preview"]["review_id"] = service.invoke(
        "review.album.inspect", {"path": str(first)}
    )["review_id"]
    return arguments


@pytest.mark.parametrize("sound", [_PRINT, _OTHER, None], ids=["match", "different", "unknown"])
def test_reader_checks_all_three_and_never_clears_pending(
    album: Album, tmp_path, monkeypatch, sound
):
    from beatneat import cli

    owner, (first, *_), _ = album
    arguments = _pending(album, tmp_path)
    before = _row(owner, first)
    reads = _sound(monkeypatch, sound)
    desktop = WriterLease(owner.engine, kind="desktop", heartbeat_seconds=3600)
    assert desktop.start()
    reader = AutomationService.open(owner.paths)
    lease = cli._start_writer_lease(reader, "automation MCP server", "automation mcp")
    try:
        assert not lease.held and not reader.ai_app_access().may_apply

        def observe(_conn, _cursor, statement, *args):
            assert (
                not statement.lstrip()
                .upper()
                .startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE"))
            )

        event.listen(reader.engine, "before_cursor_execute", observe)
        monkeypatch.setattr(lease, "acquire", lambda: pytest.fail("must not try to acquire"))

        async def run():
            async with Client(create_mcp_server(reader)) as client:
                for operation, values in arguments.items():
                    reads.clear()
                    result = await client.call_tool(operation.replace(".", "_"), values)
                    assert reads == [first], (operation, result.content)
                    assert result.is_error is (sound != _PRINT), (operation, result.content)
                    if result.is_error:
                        assert "writer_lease_unavailable" not in result.content[0].text
                    else:
                        assert result.structured_content["confirmation_id"]
                    assert _row(owner, first) == before and not lease.held

        try:
            asyncio.run(run())
        finally:
            event.remove(reader.engine, "before_cursor_execute", observe)
    finally:
        lease.stop()
        desktop.stop()
        reader.close()


@pytest.mark.parametrize(
    "preview", ["review.apply.preview", "review.apply.bulk_preview", "review.album.apply.preview"]
)
def test_apply_measures_again_after_an_unleased_preview(
    album: Album, tmp_path, monkeypatch, preview
):
    owner, (first, *_), _ = album
    values = _pending(album, tmp_path)[preview]
    reads = _sound(monkeypatch, _PRINT)
    before = _row(owner, first)
    with closing(AutomationService.open(owner.paths)) as reader:
        plan = reader.invoke(preview, values)
    assert _row(owner, first) == before and reads == [first]
    writer = WriterLease(owner.engine, kind="desktop")
    assert writer.start()
    try:
        owner.invoke(
            preview.replace("preview", "execute"),
            {**values, "confirmation_id": plan["confirmation_id"]},
        )
        assert reads == [first, first]
        assert not _row(owner, first).recording_check_pending
    finally:
        writer.stop()


def test_unleased_preview_uses_fresh_tags_without_committing_them(approved, monkeypatch):
    seed, service = approved
    path = seed.source_path
    before = _row(service, path)
    tags = ID3(path)
    tags.setall("TIT2", [TIT2(encoding=3, text=["External song"])])
    tags.save(path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    options = {"path": path, "candidate_id": seed.candidate_id, "lock_title": True}
    # The approval was given for the tags as they were. A reader only says so.
    with pytest.raises(WriteRefusedError, match="values under Now changed"):
        service.preview_review_apply(**options)
    assert _row(service, path) == before and reads == [path]
    writer = WriterLease(service.engine, kind="desktop")
    assert writer.start()
    try:
        with pytest.raises(WriteRefusedError, match="values under Now changed"):
            service.preview_review_apply(**options)
        after = _row(service, path)
        assert after.title == "External song" and after.review_state == "required"
        service.approve(path, seed.candidate_id)
        assert "External song" in str(service.preview_review_apply(**options))
    finally:
        writer.stop()


def test_desktop_can_confirm_a_reader_plan_only_for_the_same_bytes(approved, monkeypatch):
    seed, service = approved
    path = seed.source_path
    before = _row(service, path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    documents = []
    original = service._build_file_manifest

    def capture(**kwargs):
        resolved = original(**kwargs)
        documents.append(resolved.manifest)
        return resolved

    monkeypatch.setattr(service, "_build_file_manifest", capture)
    service.preview_review_apply(path, seed.candidate_id)
    assert _row(service, path) == before
    recheck_confirmed_recordings(service.session_factory, service._settings(), tuple(documents))
    assert reads == [path, path]
    assert _row(service, path).modified_time_ns == path.stat().st_mtime_ns


def test_losing_the_role_during_measurement_returns_a_plan_without_a_refresh(approved, monkeypatch):
    from beatneat.application import review_recording

    seed, service = approved
    path = seed.source_path
    before = _row(service, path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    writer = WriterLease(service.engine, kind="desktop", acquire_in_background=False)
    assert writer.start()
    try:
        measure = review_recording._measure

        def relinquish(*args):
            result = measure(*args)
            writer.release()
            return result

        monkeypatch.setattr(review_recording, "_measure", relinquish)
        plan = service.preview_review_apply(path, seed.candidate_id)
        assert plan["confirmation_id"] and reads == [path] and not writer.held
        assert _row(service, path) == before
    finally:
        writer.stop()


@pytest.mark.parametrize("condition", ["busy", "stale", "expired", "draining", "blocked"])
def test_busy_or_ineligible_writer_only_plans(approved, monkeypatch, condition):
    """A matching observation is optional. No waiting, acquisition or stale authority."""
    from beatneat.db.writer_lease import WriterDrainingError

    seed, service = approved
    path = seed.source_path
    before = _row(service, path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    writer = WriterLease(service.engine, kind="desktop", heartbeat_seconds=3600)
    assert writer.start()

    def deny():
        raise WriterDrainingError("No new writes.")

    def no_wait(conn, _cursor, sql, *_args):
        if sql == "BEGIN IMMEDIATE":
            # The check is structural, independent of scheduling and machine speed.
            assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 0

    try:
        with service.engine.connect() as connection:
            if condition == "busy":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            elif condition == "stale":
                # Another process took over before the cached held flag noticed.
                connection.exec_driver_sql("DELETE FROM writer_leases WHERE id=1")
                connection.commit()
                assert writer.held
            elif condition == "expired":
                # The token still matches but the lease no longer has a live owner.
                monkeypatch.setattr("beatneat.db.writer_lease._local_owner", lambda *_: False)
            elif condition == "draining":
                writer.admit = deny
            else:
                service.derived_writes_gate = lambda: False
            event.listen(service.engine, "before_cursor_execute", no_wait)
            try:
                plan = service.preview_review_apply(path, seed.candidate_id)
            finally:
                event.remove(service.engine, "before_cursor_execute", no_wait)
            assert plan["confirmation_id"] and reads == [path]
            assert _row(service, path) == before
    finally:
        writer.stop()


@pytest.mark.parametrize("sound", [_OTHER, None], ids=["different", "timeout"])
def test_pending_confirmation_never_carries_a_readers_measurement_into_apply(
    album: Album,
    tmp_path,
    monkeypatch,
    sound,
):
    from beatneat.application.write_readiness import WriteRefusedError

    owner, (first, *_), _ = album
    values = _pending(album, tmp_path)["review.apply.preview"]
    reads = _sound(monkeypatch, _PRINT)
    plan = owner.invoke("review.apply.preview", values)
    assert reads == [first]
    before = _row(owner, first)
    assert before.recording_check_pending
    content = first.read_bytes()
    reads = _sound(monkeypatch, sound)
    with pytest.raises(WriteRefusedError) as failure:
        owner.invoke("review.apply.execute", {**values, "confirmation_id": plan["confirmation_id"]})
    assert failure.value.refusal.reason == "source_changed"
    assert reads == [first] and first.read_bytes() == content and _row(owner, first) == before
