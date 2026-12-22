"""Only one checked album at its displayed locations can leave Recovery attention."""

import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from tests.unit.application.test_move_without_copy import (
    _partial,
    _phases,
    _tree,
)

from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.automation.ai_app_limits import looks_or_prepares
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.db.models import AppSettingModel
from beatneat.db.move_journal import MoveJournal
from beatneat.db.writer_lease import WriterLease
from beatneat.platform_paths import AppPaths

KEEP = "history.recovery_attention.keep_album_move"
PREVIEW = KEEP + ".preview"
CHECKED = "I checked these files and leave them where they are."


@contextmanager
def _writer(root):
    paths = AppPaths(root, root / "cache", root / "logs", root / "test.sqlite")
    service = AutomationService.open(paths)
    lease = WriterLease(service.engine, kind="automation call", acquire_in_background=False)
    try:
        assert lease.start()
        service.writer_lease = lease
        yield service
    finally:
        lease.stop()
        service.writer_lease = None
        service.close()


def _attention(service, root, monkeypatch):
    with monkeypatch.context() as patch:
        folder, pairs, operation = _partial(root, service.session_factory, patch)
    _, source, target = pairs[0]
    shutil.copyfile(target, source)
    mover = MoveWithoutCopy(service.session_factory, projection=None)
    assert mover.recover_pending().attention == (operation,)
    assert operation in mover.needing_attention()
    return operation, folder, pairs


def _approve(service, operation):
    result = service.invoke(PREVIEW, {"operation_id": operation})
    assert result["operation_id"] == operation
    assert result["state"] == "RECOVERY_REQUIRED" and not result["media_changed"]
    return {"operation_id": operation, "confirmation_id": result["confirmation_id"]}


def test_only_the_preview_is_available_to_apps_limited_to_preparation():
    catalog = {item.name: item for item in _CAPABILITIES}
    for name in (PREVIEW, KEEP):
        assert catalog[name].mutates_database
        assert not catalog[name].mutates_media and not catalog[name].uses_network
    assert catalog[KEEP].confirmation == "confirmation_id"
    assert looks_or_prepares(PREVIEW, {})
    assert not looks_or_prepares(KEEP, {})


def test_a_kept_album_no_longer_sends_the_person_back_to_recovery_attention():
    from beatneat.automation.whole_rename import _outcome_note

    assert "Recovery attention" in _outcome_note("RECOVERY_REQUIRED")
    assert "left" in _outcome_note("KEPT")
    assert "Recovery attention" not in _outcome_note("KEPT")


@pytest.mark.parametrize("note", ["", "I also checked the other folder."])
def test_a_second_call_can_leave_just_the_previewed_files_in_place(tmp_path, monkeypatch, note):
    with _writer(tmp_path) as service:
        operation, folder, pairs = _attention(service, tmp_path, monkeypatch)
        before = _tree(folder)
        preview = service.invoke(PREVIEW, {"operation_id": operation})
        assert preview["operation_id"] == operation
        assert preview["state"] == "RECOVERY_REQUIRED" and not preview["media_changed"]
        assert len(preview["locations"]) == len(pairs)
        for row, (kind, source, target) in zip(preview["locations"], pairs, strict=True):
            assert (row["kind"], row["source"], row["target"]) == (kind, str(source), str(target))
            assert row["message"] and row["where"]
        assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"
        choice = {"operation_id": operation, "confirmation_id": preview["confirmation_id"]}
    with _writer(tmp_path) as service:
        result = service.invoke(KEEP, {**choice, **({"note": note} if note else {})})
        assert result["outcome"] == "kept" and not result["media_changed"]
        assert result["operation_id"] == operation
        with pytest.raises(ValueError):
            service.invoke(KEEP, choice)
        with pytest.raises(ValueError, match="already"):
            service.invoke(PREVIEW, {"operation_id": operation})
        saved = MoveJournal(service.session_factory).load(operation)
        assert saved.last.phase == "KEPT" and saved.last.details["note"].startswith(CHECKED)
        assert note in saved.last.details["note"]
        assert _tree(folder) == before


def test_a_changed_location_consumes_the_choice_even_if_the_file_returns(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        operation, folder, pairs = _attention(service, tmp_path, monkeypatch)
        choice = _approve(service, operation)
        source = pairs[-1][1]
        aside = tmp_path / "aside.jpg"
        source.rename(aside)
        before = _tree(folder)
        with pytest.raises(ValueError, match="changed"):
            service.invoke(KEEP, choice)
        assert _tree(folder) == before
        aside.rename(source)
        with pytest.raises(ValueError, match=r"review|[Pp]review"):
            service.invoke(KEEP, choice)
        assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"


def test_replaced_cross_album_and_malformed_confirmations_are_inert(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        first, _, _ = _attention(service, tmp_path / "first", monkeypatch)
        other, _, _ = _attention(service, tmp_path / "other", monkeypatch)
        old = _approve(service, first)
        choice = _approve(service, first)
        assert old != choice
        for wrong in (
            old,
            {"operation_id": first},
            {**choice, "operation_id": other},
            {**choice, "note": "x" * 501},
            {**choice, "note": True},
            {**choice, "locations": []},
            {**choice, "confirmation_id": uuid4().hex},
        ):
            with pytest.raises(ValueError):
                service.invoke(KEEP, wrong)
        for operation in (first, other):
            assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"
        assert service.invoke(KEEP, choice)["outcome"] == "kept"


def test_unknown_waiting_and_unleased_previews_are_refused(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        with pytest.raises(ValueError, match=r"[Uu]nknown|not found"):
            service.invoke(PREVIEW, {"operation_id": uuid4().hex})
        _, _, ongoing = _partial(tmp_path, service.session_factory, monkeypatch)
        with pytest.raises(ValueError, match="MEMBER_MOVED"):
            service.invoke(PREVIEW, {"operation_id": ongoing})
        monkeypatch.setattr(service, "writer_lease", None)
        with pytest.raises(ValueError, match="writer"):
            service.invoke(PREVIEW, {"operation_id": ongoing})


@pytest.mark.parametrize("seconds", [-1, 600])
def test_a_confirmation_cannot_outlive_its_ten_minute_window(tmp_path, monkeypatch, seconds):
    from beatneat.automation import album_move_recovery

    with _writer(tmp_path) as service:
        operation, _, _ = _attention(service, tmp_path, monkeypatch)
        clock = Mock(wraps=datetime)
        clock.now.return_value = datetime(2026, 12, 21, tzinfo=UTC)
        monkeypatch.setattr(album_move_recovery, "datetime", clock)
        choice = _approve(service, operation)
        clock.now.return_value += timedelta(seconds=seconds)
        with pytest.raises(ValueError, match=r"[Pp]review"):
            service.invoke(KEEP, choice)
        clock.now.return_value -= timedelta(seconds=seconds)
        with pytest.raises(ValueError, match=r"[Pp]review"):
            service.invoke(KEEP, choice)
        assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"


def test_a_corrupt_confirmation_does_not_close_any_move(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        operation, _, _ = _attention(service, tmp_path, monkeypatch)
        choice = _approve(service, operation)
        with service.session_factory.begin() as session:
            session.get(AppSettingModel, "album-move-keep-v1-" + operation).value = "{"
        with pytest.raises(ValueError, match=r"[Pp]review"):
            service.invoke(KEEP, choice)
        assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"


def test_the_same_writer_must_hold_the_journal_commit(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        operation, _, _ = _attention(service, tmp_path, monkeypatch)
        choice = _approve(service, operation)
        original = MoveWithoutCopy.keep

        def lose_acquisition(mover, *args, **kwargs):
            monkeypatch.setattr(service, "derived_writes_gate", lambda: False)
            return original(mover, *args, **kwargs)

        monkeypatch.setattr(MoveWithoutCopy, "keep", lose_acquisition)
        with pytest.raises(ValueError, match="writer"):
            service.invoke(KEEP, choice)
        assert _phases(service.session_factory, operation)[-1] == "RECOVERY_REQUIRED"


def test_two_confirmations_racing_for_one_preview_can_only_close_it_once(tmp_path, monkeypatch):
    with _writer(tmp_path) as service:
        operation, folder, _ = _attention(service, tmp_path, monkeypatch)
        choice = _approve(service, operation)
        before = _tree(folder)
        start = Barrier(2, timeout=10)

        def decide():
            start.wait()
            try:
                return service.invoke(KEEP, choice)["outcome"]
            except ValueError:
                return "refused"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(decide) for _ in range(2)]
            assert sorted(f.result(timeout=30) for f in futures) == ["kept", "refused"]
        assert _phases(service.session_factory, operation).count("KEPT") == 1
        assert _tree(folder) == before
