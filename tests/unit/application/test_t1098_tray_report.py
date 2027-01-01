"""Local help uses fixed data, a preview and a brand-new file."""

from pathlib import Path

import pytest
from tests.unit.application.test_t1098_tray_logs import record

from beatneat.application.service_control import View
from beatneat.application.tray_health import HealthFacts
from beatneat.application.tray_logs import LogTail, read_logs

POISON = (
    "HiddenSongTitle",
    r"C:\Users\FabricatedAccount\PrivateArtist\Song.mp3",
    "fabricated@example.invalid",
    "not-a-key-ONLY-A-TEST",
    "A1b2C3d4E5",
    "https://private.invalid/?parameter=hide-me",
)


def tainted_records():
    import json

    text = " ".join(POISON)
    fields = (
        "timestamp event message logger level error error_type error_kind errno winerror "
        "error_number error_code exception traceback event_type operation_kind operation action "
        "file title "
        "path key user artist account address source reason step status "
        "acoustid_application_key Acoustid-App-Key Acoustid-User-Key"
    )
    unsafe = dict.fromkeys(fields.split(), text)
    return (
        (json.dumps(unsafe) + "\n").encode()
        + record(text, 14, details=unsafe)
        + record("desktop_maintenance", 14, action=text, operation=text, event_type="FAILED")
        + record(
            "workflow_activity",
            13,
            **{k: v for k, v in unsafe.items() if k not in {"event", "timestamp"}},
        )
        + record(
            "desktop_startup_failed", 12, error_type="PermissionError", winerror=5, message=text
        )
        + record("settings_saved", 11, message=text)
    )


def test_report_uses_specific_facts_and_no_free_text(tmp_path):
    from beatneat.application.tray_report import make_report

    (tmp_path / "beatneat.jsonl").write_bytes(tainted_records())
    tail = read_logs(tmp_path)
    facts = HealthFacts(11, 17, minimum_percent=4, checked=5, folders=6, reached=4)
    text = make_report(View("ready", health=facts), tail)
    assert "Made" in text and "No music names, no folders, no keys, no accounts." in text
    assert "11 days" not in text and "17 %" not in text and "4 %" not in text
    assert "4 of 6" in text and "5 checked" in text
    assert "PermissionError" in text and "Windows error 5" in text
    assert "short summaries" in text and "before filtering" in text
    assert all(term not in text for term in POISON)
    assert all(
        term not in make_report(View(term, health=HealthFacts(term, term)), tail) for term in POISON
    )


def test_save_is_exact_and_never_overwrites(tmp_path, monkeypatch):
    from beatneat.application.tray_report import make_report, save_report

    monkeypatch.chdir(tmp_path)
    text = make_report(None, LogTail(()))
    report = tmp_path / "new.txt"
    save_report(report, text)
    assert report.read_bytes() == text.encode("utf-8")
    with pytest.raises(FileExistsError):
        save_report(report, "a later preview")
    assert report.read_bytes() == text.encode("utf-8")
    for path in (
        Path("relative.txt"),
        tmp_path / "NUL.txt",
        tmp_path / "report:stream.txt",
        tmp_path / "old.mp3",
        tmp_path / "nested" / ".." / "invalid.txt",
        tmp_path / "missing" / "report.txt",
    ):
        with pytest.raises(OSError):
            save_report(path, text)
    assert list(tmp_path.iterdir()) == [report]


def test_invalid_destinations_need_no_drive_probe(tmp_path, monkeypatch):
    from beatneat.application import recovery_limit, tray_report

    def refuse_probe(_):
        pytest.fail("A relative or parent path must not cause a drive lookup.")

    monkeypatch.setattr(recovery_limit, "recovery_volume_kind", refuse_probe)
    for path in (Path("relative.txt"), tmp_path / "nested" / ".." / "report.txt"):
        with pytest.raises(OSError):
            tray_report.save_report(path, "preview")


def test_shared_drive_is_counted_once_without_the_reminder_setting():
    from beatneat.application.tray_report import make_report

    facts = HealthFacts(
        7,
        15,
        data_free=5,
        data_total=15,
        recovery_free=5,
        recovery_total=15,
        recovery_drive=1,
    )
    report = make_report(View("ready", health=facts), LogTail(()))
    assert "Backup reminder" not in report
    assert "Data, Recovery" in report and report.count("5 of 15 bytes free") == 1


def test_only_failures_and_warnings_show_typed_codes(tmp_path):
    from beatneat.application.tray_report import make_report

    (tmp_path / "beatneat.jsonl").write_bytes(
        record("settings_saved", error_type="OSError", errno=4141)
        + record("settings_refresh_failed", error="OSError: WinError 25252", errno="12345")
        + record("settings_refresh_failed", error_type="TimeoutError", errno=110)
        + record("settings_refresh_failed", error_type=["secret"], winerror=True, errno=987654)
    )
    text = make_report(None, read_logs(tmp_path))
    assert "TimeoutError" in text and "System error 110" in text
    for private in ("4141", "OSError", "25252", "12345", "secret", "True", "987654"):
        assert private not in text


def test_new_arrival_during_save_wins(tmp_path, monkeypatch):
    from beatneat.application import database_maintenance, tray_report

    real_publish = database_maintenance.publish_new_file

    def race(temporary, target):
        target.write_bytes(b"other")
        real_publish(temporary, target)

    monkeypatch.setattr(database_maintenance, "publish_new_file", race)
    target = tmp_path / "report.txt"
    with pytest.raises(FileExistsError):
        tray_report.save_report(target, "preview")
    assert target.read_bytes() == b"other" and list(tmp_path.iterdir()) == [target]
