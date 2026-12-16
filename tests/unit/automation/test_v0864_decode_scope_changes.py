"""0.8.64 (review T1008p): Continue and Deep Check-up when files or the scope change mid-run.

* Coordinator ruling 1: before a credit spares a file, Continue checks the file on disk (its
  size and modification time). A file changed since the run counted it stays to do and is read,
  without a rescan; one that cannot be found is read too, and fails with its usual reason.
* Ruling 2: the check-up records the Library's generation with its count. When the Library
  changed since, a stage counts again ("The library changed since this check-up counted, so it
  counted again.") and is judged on the new count: a newcomer never fills an old count, and a
  path saved again after a rescan counts once.
* Ruling 3: the walks after failed decodes are judged by what they saved, and each file counts
  once across both phases.
* Ruling 4: a run's totals count distinct files: never ``processed`` > ``in_scope``, and
  "Verified N files" counts each file once.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_decode_saves import _more_tracks, _resume
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _decoded, _earlier, _row, _store

from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import verification_key
from beatneat.ui.decode_verify_dialog import _with_earlier, result_text

__all__ = ["library"]

RECOUNTED = "The library changed since this check-up counted, so it counted again."


def _decodes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        if not Path(name).exists():
            return name, None, None, "unavailable"
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    return calls


def _append(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"new synthetic bytes")


def _paused_all(service: Any, files: list[Path], calls: list[str]) -> tuple[Path, Path, Any, Any]:
    first, second = sorted(files, key=verification_key)[:2]
    options = {"mode": "all", "paths": [first, second], "limit": 2}
    part = service.audit_decodes(**options, is_cancelled=lambda: bool(calls))
    assert part["stored"] == 1 and calls == [str(first)], part
    calls.clear()
    return first, second, options, part


def _checkup(service: Any, **options: Any) -> dict[str, Any]:
    return service.run_library_checkup(deep=True, checks=["decode_verify"], **options)


def _other_run_walks(service: Any, path: Path) -> None:
    walked = _earlier(path, crc_studied=True, stream_state="checked", stream_frames=28)
    assert _store(service).put_many([walked]) == 1


# -- ruling 1: a credit spares a file only while it is the counted bytes on disk (Medium) -------


def test_every_file_again_continue_reads_a_file_changed_before_a_rescan(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    calls = _decodes(monkeypatch)
    first, _second, options, part = _paused_all(service, files, calls)
    _append(first)  # no rescan: the Library still has the counted bytes
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert str(first) in calls, (calls, resumed)
    assert resumed["status"] != "completed", resumed
    assert resumed["unsaved"].get("needs_scan") == 1, resumed  # it says to scan it


def test_a_credited_file_that_cannot_be_found_is_read_and_fails_as_usual(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    calls = _decodes(monkeypatch)
    first, _second, options, part = _paused_all(service, files, calls)
    first.unlink()
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert str(first) in calls, calls
    assert resumed["unavailable"] == 1 and verification_key(first) in resumed["unread"], resumed


def test_an_unchanged_credited_file_is_still_spared(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    calls = _decodes(monkeypatch)
    _first, second, options, part = _paused_all(service, files, calls)
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert calls == [str(second)] and resumed["status"] == "completed", (calls, resumed)


# -- ruling 4: totals count distinct files (Low) -------------------------------------------------


def test_a_file_checked_again_after_new_bytes_counts_once_in_the_totals(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    calls = _decodes(monkeypatch)
    first, second, options, part = _paused_all(service, files, calls)
    _append(first)
    service.scan(selected_files=[first])
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert sorted(calls) == sorted([str(first), str(second)]), calls
    assert resumed["checkpoint"]["processed"] == 2 <= resumed["in_scope"], resumed["checkpoint"]
    merged = _with_earlier(part, resumed)
    assert merged["processed"] == merged["stored"] == 2, merged
    assert result_text(merged).startswith("Verified 2 files."), result_text(merged)


# -- ruling 2: a stage is judged on the count of the Library as it is (Medium) ------------------


def test_a_newcomer_does_not_fill_the_count_it_was_not_in(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    target, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(target), *(_earlier(p, codec="flac") for p in others)])
    _decodes(monkeypatch)

    def another_run_after_count(_done: int, _total: int, message: str) -> None:
        if message == "Running the read-only deep check-up":
            _other_run_walks(service, target)

    part = _checkup(service, progress=another_run_after_count)
    assert part["items"][0]["reason"] == "checked_elsewhere", part
    (newcomer,) = _more_tracks(service, music, 4)
    resumed = _checkup(service, previous_result=part)
    item = resumed["items"][0]
    assert RECOUNTED in item["summary"], item
    # Counted again: only the newcomer is due now, and it is judged on that count.
    assert resumed["checkpoint"]["scope"]["decode_verify"] == 1, resumed
    assert resumed["checkpoint"]["done"]["decode_verify"] == 1, resumed
    assert _row(service, newcomer) is not None


def test_a_path_saved_again_after_a_rescan_counts_once_and_the_rest_is_checked(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second, third = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(third, codec="flac")])
    calls = _decodes(monkeypatch)
    paused = _checkup(service, is_cancelled=lambda: bool(calls))
    assert paused["checkpoint"]["done"]["decode_verify"] == 1, paused
    assert paused["checkpoint"]["scope"]["decode_verify"] == 2, paused
    _append(first)
    service.scan(selected_files=[first])
    calls.clear()
    resumed = _checkup(service, previous_result=paused)
    item = resumed["items"][0]
    assert sorted(calls) == sorted([str(first), str(second)]), calls
    assert _row(service, second) is not None
    assert RECOUNTED in item["summary"], item
    assert resumed["checkpoint"]["scope"]["decode_verify"] == 2, resumed
    assert resumed["checkpoint"]["done"]["decode_verify"] == 2, resumed


def test_an_unchanged_library_keeps_the_count_on_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    target, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(target), *(_earlier(p, codec="flac") for p in others)])

    def another_run_after_count(_done: int, _total: int, message: str) -> None:
        if message == "Running the read-only deep check-up":
            _other_run_walks(service, target)

    part = _checkup(service, progress=another_run_after_count)
    resumed = _checkup(service, previous_result=part)
    item = resumed["items"][0]
    assert item["reason"] == "checked_elsewhere" and RECOUNTED not in item["summary"], item
    assert resumed["checkpoint"]["scope"]["decode_verify"] == 1, resumed
    assert resumed["checkpoint"]["done"]["decode_verify"] == 0, resumed


# -- ruling 3: walks after failed decodes are judged by what they saved (Low) -------------------


def test_a_walk_another_run_made_does_not_hide_the_stages_failed_decode(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    target, *others = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(target, decode_warnings=2000), *(_earlier(p, codec="flac") for p in others)]
    )
    monkeypatch.setattr(
        decode_verify_runs,
        "verify_detached",
        lambda name, **_: (name, None, None, "the synthetic decoder stopped midway"),
    )
    real_audit = service.audit_decodes

    def another_run_walks_first(**options: Any) -> dict[str, Any]:
        if options.get("mode") == "stream_only":
            _other_run_walks(service, target)
        return real_audit(**options)

    monkeypatch.setattr(service, "audit_decodes", another_run_walks_first)
    result = _checkup(service)
    item = result["items"][0]
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert item["saved"] == 0 and item["incomplete"], item
    assert item["reason"] == "not_completed", item
    assert "the decode was not completed" in item["summary"], item


def test_a_file_that_failed_twice_counts_once_beside_one_checked_elsewhere(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    failing, elsewhere, settled = sorted(files, key=verification_key)
    _store(service).put_many(
        [
            _earlier(failing, decode_warnings=2000),
            _earlier(elsewhere),
            _earlier(settled, codec="flac"),
        ]
    )
    monkeypatch.setattr(
        decode_verify_runs,
        "verify_detached",
        lambda name, **_: (name, None, None, "the synthetic decoder stopped midway"),
    )
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda name, *_: (name, None, 0, "unreadable")
    )

    def another_run_after_count(_done: int, _total: int, message: str) -> None:
        if message == "Running the read-only deep check-up":
            _other_run_walks(service, elsewhere)

    result = _checkup(service, progress=another_run_after_count)
    item = result["items"][0]
    assert result["checkpoint"]["scope"]["decode_verify"] == 2, result
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert item["reason"] == "not_read", item
    assert "the decode was not completed" in item["summary"], item
    assert "already checked by another run" in item["summary"], item
