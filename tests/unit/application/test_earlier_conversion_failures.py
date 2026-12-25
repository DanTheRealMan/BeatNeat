"""A terminal failure is evidence to check, never a request to continue the transaction."""

from pathlib import Path

import pytest
from tests.unit.application import test_format_conversion_transactions as formats
from tests.unit.application import test_v0742_lossless_conversion_service as lossless

from beatneat.application import format_conversion_transactions, volume_reachability
from beatneat.db.engine import create_session_factory


def _report(factory):
    from beatneat.application.earlier_failures import check_earlier_failures

    return check_earlier_failures(factory)


def _failed_conversion(tmp_path, monkeypatch, *, name="Track.wav", stop="COMMITTED"):
    codec = formats.FakeCodec()
    factory, root, item, transaction = formats._setup(tmp_path, name, codec)
    original = transaction._add

    def fail(identifier, phase, *args, **kwargs):
        if phase == stop:
            raise PermissionError("Synthetic interruption at the last check")
        original(identifier, phase, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(transaction, "_add", fail)
        entry = transaction.execute(
            item,
            options=formats._OPTIONS,
            recovery_root=root,
            run_id="a" * 32,
            codec=codec,
            apply_tags=lambda *_: None,
        )
        if stop == "UNDONE":
            entry = transaction.undo(entry.entry_id)
    assert entry.state == ("UNDO_FAILED" if stop == "UNDONE" else "RECOVERY_REQUIRED")
    return factory, item, transaction, entry


def _layout(paths):
    return {
        path: (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
        if path.exists()
        else None
        for path in paths
    }


@pytest.mark.parametrize("name", ["Track.wav", "Track.flac"])
@pytest.mark.parametrize("stop", ["COMMITTED", "UNDONE"])
def test_unrecorded_conversion_and_undo_are_classified_only(tmp_path, monkeypatch, name, stop):
    factory, item, transaction, entry = _failed_conversion(
        tmp_path, monkeypatch, name=name, stop=stop
    )
    engine = factory.kw["bind"]
    try:
        backup = Path(entry.started["backup"])
        paths = [item.source, item.target, backup, backup.with_name("converted.flac")]
        layout = _layout(paths)
        before = transaction.journal.events(entry.entry_id)
        with monkeypatch.context() as away:
            away.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            assert _report(factory).items[0].finding == "waiting"
        engine.dispose()
        for _ in range(2):
            (row,) = _report(create_session_factory(engine)).items
            assert row.operation_id == entry.entry_id
            assert row.finding == ("original" if stop == "UNDONE" else "output")
            assert row.undo == (stop == "UNDONE")
            assert row.recorded_at == before[-1].occurred_at
            assert row.planned == ("Undo the conversion." if row.undo else "Convert to FLAC.")
            assert row.outcome == ("Undo failed." if row.undo else "Recovery was needed.")
            assert transaction.journal.events(entry.entry_id) == before
            assert _layout(paths) == layout
    finally:
        engine.dispose()


@pytest.mark.parametrize("case", ["occupied", "changed", "same_bytes", "missing", "changed_copy"])
def test_a_contradiction_never_proves_a_conversion(tmp_path, monkeypatch, case):
    factory, item, transaction, entry = _failed_conversion(tmp_path, monkeypatch)
    try:
        backup = Path(entry.started["backup"])
        if case == "occupied":
            item.source.write_bytes(b"a different song")
        elif case == "changed":
            item.target.write_bytes(b"x" * item.target.stat().st_size)
        elif case == "same_bytes":
            parked = item.target.rename(tmp_path / "parked")
            item.target.write_bytes(parked.read_bytes())
        elif case == "missing":
            backup.rename(tmp_path / "parked")
        else:
            backup.write_bytes(b"x" * backup.stat().st_size)
        paths = [item.source, item.target, backup]
        before = _layout(paths)
        assert _report(factory).items[0].finding == "uncertain"
        assert transaction.journal.entry(entry.entry_id) == entry
        assert _layout(paths) == before
    finally:
        factory.kw["bind"].dispose()


def test_an_undo_that_finished_later_is_skipped_before_drive_access(tmp_path, monkeypatch):
    codec = formats.FakeCodec()
    factory, root, item, transaction = formats._setup(tmp_path, "Track.wav", codec)
    try:
        entry = transaction.execute(
            item,
            options=formats._OPTIONS,
            recovery_root=root,
            run_id="d" * 32,
            codec=codec,
            apply_tags=lambda *_: None,
        )
        item.source.write_bytes(b"occupied")
        assert transaction.undo(entry.entry_id).state == "UNDO_FAILED"
        assert _report(factory).items[0].finding == "uncertain"
        item.source.rename(tmp_path / "parked")
        assert _report(factory).items[0].finding == "output"
        assert transaction.undo(entry.entry_id).state == "UNDONE"

        def unexpected(*args, **kwargs):
            pytest.fail("No checks of superseded receipts")

        monkeypatch.setattr(volume_reachability, "volume_answers", unexpected)
        assert _report(factory).total == 0
    finally:
        factory.kw["bind"].dispose()


def test_an_original_that_was_copied_back_by_hand_is_found(tmp_path, monkeypatch):
    """0.9.9: the failed Undo noted that neither file was there. That does not stop the check."""
    codec = formats.FakeCodec()
    factory, root, item, transaction = formats._setup(tmp_path, "Track.wav", codec)
    original = item.source.read_bytes()
    try:
        entry = transaction.execute(
            item,
            options=formats._OPTIONS,
            recovery_root=root,
            run_id="d" * 32,
            codec=codec,
            apply_tags=lambda *_: None,
        )

        def refuse(*_args, **_kwargs):
            raise ValueError("Synthetic refusal")

        with monkeypatch.context() as patch:
            patch.setattr(format_conversion_transactions, "_publish_without_replace", refuse)
            held = transaction.undo(entry.entry_id)
        assert (
            held.state == "UNDO_FAILED" and held.outcome[format_conversion_transactions.SONG_AWAY]
        )
        assert not item.source.exists() and not item.target.exists()
        item.source.write_bytes(original)
        assert _report(factory).items[0].finding == "original"
    finally:
        factory.kw["bind"].dispose()


def test_transient_read_error_keeps_the_count_for_another_check(tmp_path, monkeypatch):
    factory, item, transaction, entry = _failed_conversion(tmp_path, monkeypatch)
    try:
        capture = format_conversion_transactions.capture_file_identity

        def lose_access(path):
            if path == item.target:
                raise PermissionError("private synthetic path")
            return capture(path)

        with monkeypatch.context() as patch:
            patch.setattr(format_conversion_transactions, "capture_file_identity", lose_access)
            report = _report(factory)
            assert report.items[0].finding == "waiting"
            assert "private synthetic path" not in repr(report)
        assert _report(factory).items[0].finding == "output"
        assert transaction.journal.entry(entry.entry_id) == entry
    finally:
        factory.kw["bind"].dispose()


def test_verified_flac_at_a_failed_promotion_needs_its_real_checkpoint(tmp_path):
    harness = lossless.Harness(tmp_path)
    try:
        source = harness.media / "a.wav"
        lossless.write_wav(source)
        target = source.with_suffix(".flac")
        target.write_bytes(b"synthetic verified FLAC")
        operation = "a" * 32
        stage = lossless._started(harness, source, operation)
        proof = {"flac_sha256": lossless._sha(target), "flac_size_bytes": target.stat().st_size}
        for phase, details in (
            ("VERIFIED", {"verification": proof}),
            ("FAILED", {"outcome": "interrupted"}),
        ):
            harness.store.append(
                operation_id=operation,
                event_type=phase,
                source_path=source,
                message="Synthetic interruption",
                details=details,
            )
        factory = harness.store.session_factory
        before = harness.store.events(operation)
        layout = _layout((source, target, stage))
        (row,) = _report(factory).items
        assert row.finding == "output"
        assert row.recorded_at == before[-1].occurred_at
        assert row.planned == "Convert to FLAC." and row.outcome == "The change failed."
        assert _layout((source, target, stage)) == layout
        stage.write_bytes(target.read_bytes())
        assert _report(factory).items[0].finding == "uncertain"
        stage.rename(tmp_path / "kept")
        target.write_bytes(b"x" * target.stat().st_size)
        assert _report(factory).items[0].finding == "uncertain"
        assert harness.store.events(operation) == before
    finally:
        harness.engine.dispose()


def test_failed_lossless_undo_needs_its_exact_recovery_copy(tmp_path):
    harness = lossless.Harness(tmp_path)
    try:
        source = harness.media / "a.wav"
        lossless.write_wav(source)
        result = lossless._convert(harness.service(), source)
        entry = result["items"][0]
        operation = entry["operation_id"]
        for phase in ("UNDO_STARTED", "UNDO_FAILED"):
            harness.store.append(
                operation_id=operation, event_type=phase, source_path=source, message="stopped"
            )
        factory = harness.store.session_factory
        (row,) = _report(factory).items
        assert row.finding == "output" and row.undo
        Path(entry["original_recovery_path"]).rename(tmp_path / "lost")
        assert _report(factory).items[0].finding == "uncertain"
        assert harness.store.operation(operation).state == "UNDO_FAILED"
    finally:
        harness.engine.dispose()


def test_the_check_bounds_the_page_and_keeps_the_order_and_rows_read_before_cancel(
    tmp_path, monkeypatch
):
    from beatneat.application import earlier_failures, parallel_work

    for name in ("One.wav", "Two.wav", "Three.wav", "Four.wav"):
        factory, *_ = _failed_conversion(tmp_path, monkeypatch, name=name)
        factory.kw["bind"].dispose()
    original = parallel_work.ordered_map
    pool_calls = []
    observed = []
    cancelled = False

    def pooled(function, plans, **kwargs):
        # Real shared processes, with no open database session in their arguments.
        assert factory.kw["bind"].pool.checkedout() == 0
        pool_calls.append((kwargs["processes"], kwargs["window"], kwargs["chunk_size"]))
        yield from original(function, plans, **kwargs)

    def progress(done, total, row):
        nonlocal cancelled
        observed.append((done, total, None if row is None else Path(row.path).name))
        if done == 1:
            cancelled = True

    monkeypatch.setattr(parallel_work, "ordered_map", pooled)
    monkeypatch.setattr(parallel_work, "file_read_processes", lambda settings: 2)
    try:
        report = earlier_failures.check_earlier_failures(
            factory, limit=2, offset=1, progress=progress, cancelled=lambda: cancelled
        )
        assert pool_calls == [(2, 2, 1)]
        assert observed == [(0, 2, None), (1, 2, "Two.wav")]
        assert report.available == 4 and report.checked == 1 and report.cancelled
        assert report.counts["output"] == report.total == 1
        assert report.next_offset == 2
        continued = earlier_failures.check_earlier_failures(factory, offset=report.next_offset)
        assert [Path(item.path).name for item in continued.items] == ["Three.wav", "Four.wav"]
        assert continued.total == continued.counts["output"] == 2
        assert not continued.cancelled and continued.next_offset is None
    finally:
        factory.kw["bind"].dispose()
