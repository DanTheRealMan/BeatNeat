"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import hashlib
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.unit.automation.test_changed_files import engine, song
from tests.unit.automation.test_changed_files import library as _fixture

from beatneat.automation import changed_files
from beatneat.db import plex_repair_journal
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

library = _fixture


@pytest.mark.parametrize("change", ["rename", "projection_only", "substitution"])
def test_apply_then_rename_requires_a_completed_move_of_the_exact_written_bytes(tmp_path, change):
    from tests.unit.automation.test_v0736_written_twin_full_auto import _seed, _write_twin

    from beatneat.application.filename_rename import FilenameRenameService
    from beatneat.db.repositories import InventoryRepository

    seed, service = _seed(tmp_path, change)
    try:
        check = engine(service)
        check.run(remember=True)
        _write_twin(service, seed)
        rename = FilenameRenameService(service.session_factory)
        plan = rename.preview(
            (seed.source_path,),
            naming_template="{title} - {artist}.mp3",
            include_disc_when_single=False,
            backup_root=service.paths.data_dir / "backups",
        ).plan
        target = plan.members[0].target_path
        if change == "projection_only":
            seed.source_path.rename(target)
            with service.session_factory.begin() as session:
                InventoryRepository(session).relocate_filename_only(
                    source_path=seed.source_path,
                    target_path=target,
                    size_bytes=target.stat().st_size,
                    modified_time_ns=target.stat().st_mtime_ns,
                )
        else:
            rename.execute(plan, confirmation_id=plan.plan_id)
            if change == "substitution":
                target.write_bytes(target.read_bytes() + b"another edit")
        result = check.run()
        if change == "rename":
            assert result["counts"]["written"] == 1
            assert check.results(outcome="written")["items"][0]["path"] == str(target)
        else:
            assert "written" not in result["counts"]
    finally:
        service.close()


def test_apply_and_undo_keep_proven_record(tmp_path):
    from tests.unit.automation.test_v0736_written_twin_full_auto import _seed, _write_twin

    seed, service = _seed(tmp_path, "undo-proof")
    try:
        check = engine(service)
        check.run(remember=True)
        operation = _write_twin(service, seed)
        assert check.run()["counts"]["written"] == 1
        service.undo_review_apply(operation)
        assert check.run()["counts"]["written"] == 1
        assert check.run()["counts"]["same"] >= 1
    finally:
        service.close()


@pytest.mark.parametrize(
    "kind", ["audio_leveling", "edge_trim", "duration_header", "format_conversion"]
)
@pytest.mark.parametrize("event_seconds", [0, 1], ids=["older", "later"])
def test_journal_proves_new_bytes_and_undo_but_not_a_later_substitution(
    library, kind, monkeypatch, event_seconds
):
    # Windows can return one tick for both calls. The journal has microsecond
    # precision, while the comparison retains nanoseconds. Set the order here.
    start_time = datetime(2025, 1, 1, tzinfo=UTC)
    remembered_at = int(start_time.timestamp()) * 10**9 + 600
    event_time = start_time + timedelta(seconds=event_seconds)

    class JournalClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return event_time.astimezone(tz)

    monkeypatch.setattr(plex_repair_journal, "datetime", JournalClock)
    monkeypatch.setattr(
        changed_files,
        "time",
        SimpleNamespace(time_ns=lambda: remembered_at, monotonic=time.monotonic),
    )
    before = b"original"
    after = b"changed audio"
    old = song(library, data=before)
    check = engine(library)
    check.run(remember=True)
    conversion = kind == "format_conversion"
    use_format = conversion or kind == "audio_leveling"
    path = old.with_suffix(".wav") if conversion else old

    def ref(data):
        return dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())

    journal = RepairJournal(
        library.session_factory, FORMAT_CONVERSION_SPEC if use_format else AUDIO_REPAIR_SPEC
    )

    def event(stage, details):
        return NewJournalEvent("a" * 32, stage, "b" * 32, str(old), "Synthetic journal", details)

    start = (
        dict(
            target=str(path),
            enter_library=True,
            retire_source=True,
            source_bytes=ref(before),
            write_kind=kind,
        )
        if use_format
        else dict(kind=kind, size_bytes=len(before), sha256=ref(before)["sha256"])
    )
    events = [event("STARTED", start), event("STAGED", {})]
    if use_format:
        events.append(event("COMMITTED", ref(after)))
    else:
        events.extend(
            [
                event("ORIGINAL_RECOVERED", {}),
                event(
                    "REPAIRED",
                    dict(
                        size_bytes=len(after),
                        sha256=ref(after)["sha256"],
                        original_sha256=ref(before)["sha256"],
                    ),
                ),
            ]
        )
    journal.append_many(events)
    remembered_at += 2 * 10**9
    song(library, path.name, data=after)
    if event_seconds == 0:
        # Even a matching journal entry 600 ns earlier cannot prove this change.
        assert "written" not in check.run()["counts"]
        return
    assert check.run()["counts"]["written"] == 1
    path.write_bytes(b"third version")
    assert "written" not in check.run()["counts"]
    path.write_bytes(after)
    event_time = start_time + timedelta(seconds=3)
    if use_format:
        journal.append(event("UNDO_STARTED", {}))
    journal.append(event("UNDONE", {}))
    if not conversion:
        song(library, old.name, data=before)
        assert check.run()["counts"]["written"] == 1
    else:
        assert check.run()["counts"]["same"] >= 1


def test_incomplete_journal_and_wrong_before_hash_are_not_proof(library):
    path = song(library)
    check = engine(library)
    check.run(remember=True)
    path.write_bytes(b"something else")
    journal = RepairJournal(library.session_factory, AUDIO_REPAIR_SPEC)

    def event(stage, details):
        return NewJournalEvent("c" * 32, stage, "d" * 32, str(path), "Synthetic journal", details)

    journal.append(event("STARTED", dict(kind="edge_trim", size_bytes=5, sha256="0" * 64)))
    assert check.run()["counts"] == {"sound_saved": 1}
    journal.append_many(
        [
            event("STAGED", {}),
            event("ORIGINAL_RECOVERED", {}),
            event(
                "REPAIRED",
                dict(
                    size_bytes=path.stat().st_size,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                ),
            ),
        ]
    )
    assert check.run()["counts"] == {"sound_saved": 1}
