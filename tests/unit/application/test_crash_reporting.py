import json
from pathlib import Path

from beatneat.application.crash_reporting import CrashReportStore


def test_crash_report_excludes_message_locals_and_full_paths(tmp_path: Path) -> None:
    store = CrashReportStore(tmp_path)
    notice = store.begin_session(safe_mode=False)
    assert not notice.recovery_recommended
    try:
        private_value = "acoustid-secret-value"
        raise RuntimeError(f"private C:/Music/Artist/song.mp3 {private_value}")
    except RuntimeError as exc:
        store.record_exception(type(exc), exc.__traceback__, thread_name="main", safe_mode=False)

    document = json.loads(store.report_path.read_text(encoding="utf-8"))
    serialized = json.dumps(document)
    assert document["exception_type"] == "RuntimeError"
    assert document["frames"]
    assert "acoustid-secret-value" not in serialized
    assert "C:/Music" not in serialized
    assert "private_value" not in serialized
    assert all("/" not in frame["module"] for frame in document["frames"])

    store.complete_session()
    assert not tuple(tmp_path.glob("session-*.json"))


def test_abandoned_marker_requests_recovery_and_clear_is_explicit(tmp_path: Path) -> None:
    (tmp_path / "session-abandoned.json").write_text("{}", encoding="utf-8")
    (tmp_path / "crash-report.json").write_text("{}", encoding="utf-8")

    store = CrashReportStore(tmp_path)
    notice = store.begin_session(safe_mode=True)

    assert notice.abandoned_sessions == 1
    assert notice.crash_report_available
    assert notice.recovery_recommended
    assert store.clear_report()
    assert not store.report_path.exists()
    store.complete_session()
