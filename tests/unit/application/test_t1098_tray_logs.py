"""A log preview is a bounded set of local summaries, never raw diagnostic text."""

import json
import os
from pathlib import Path

import pytest


def record(name="desktop_started", day=12, **extras):
    return (
        json.dumps(dict(timestamp=f"2026-12-{day:02d}T12:00:00.123456Z", event=name, **extras))
        + "\n"
    ).encode()


def test_only_known_labels_and_times_cross_the_boundary(tmp_path):
    from beatneat.application.tray_logs import read_logs

    private = "fabricated-secret https://private.invalid M:\\Music\\Artist\\Title.mp3"
    (tmp_path / "beatneat.jsonl").write_bytes(
        record(
            "workflow_activity",
            14,
            event_type="FAILED",
            operation_kind="research",
            source=private,
            message=private,
        )
        + record(private, 13, level=private)
        + record("desktop_started", 12, message=private)
        + b"not json\n"
        + b"[" * 2000
        + b"\n"
        + record("desktop_closed", 15).rstrip()
    )
    (tmp_path / "mp3-cleaner.jsonl.2").write_bytes(record("settings_saved", 11))
    (tmp_path / "other.jsonl").write_bytes(record("server_restart", 17))
    result = read_logs(tmp_path)
    assert len(result.lines) == 4
    assert result.lines[0].kind == "Error" and "Research failed" in result.lines[0].text
    assert "Settings saved" in result.lines[-1].text
    for term in ("private", "secret", "Artist", "Title", "desktop_", "server_restart"):
        assert term not in repr(result)


def test_count_and_read_are_bounded_even_for_huge_single_lines(tmp_path, monkeypatch):
    from beatneat.application import tray_logs

    path = tmp_path / "beatneat.jsonl"
    path.write_bytes(record("desktop_closed", 20) + b"x" * 1_000_000 + b"\n" + record() * 800)
    lines = tray_logs.read_logs(tmp_path).lines
    assert len(lines) == 500 and all("Desktop started" in line.text for line in lines)
    monkeypatch.setattr(tray_logs, "_PART_BYTES", len(record()) + 1)
    assert len(tray_logs.read_logs(tmp_path).lines) == 1


def test_linked_missing_and_rotated_parts_do_not_leak(tmp_path, monkeypatch):
    from beatneat.application import tray_logs

    current = tmp_path / "beatneat.jsonl"
    source = tmp_path / "another"
    source.write_bytes(record("settings_saved"))
    os.link(source, current)
    assert not tray_logs.read_logs(tmp_path).lines
    current.unlink()
    current.write_bytes(record())
    previous = tmp_path / "beatneat.jsonl.1"
    previous.write_bytes(record("desktop_closed"))
    original = tray_logs.diagnostic_log_files

    def rotate(folder):
        files = original(folder)
        previous.unlink()
        current.rename(previous)
        return files

    monkeypatch.setattr(tray_logs, "diagnostic_log_files", rotate)
    result = tray_logs.read_logs(tmp_path)
    assert result.incomplete and len(result.lines) <= 1
    assert "closed" not in repr(result).lower()
    monkeypatch.setattr(tray_logs, "diagnostic_log_files", original)
    assert len(tray_logs.read_logs(tmp_path).lines) == 1


def test_path_replacement_before_handle_check_is_refused(tmp_path, monkeypatch):
    from beatneat.application import tray_logs

    current = tmp_path / "beatneat.jsonl"
    current.write_bytes(record())
    real_open = os.open

    def swap(path, flags):
        current.rename(tmp_path / "old")
        current.write_bytes(record("desktop_closed"))
        return real_open(path, flags)

    monkeypatch.setattr(tray_logs.os, "open", swap)
    assert not tray_logs.read_logs(tmp_path).lines


def test_folder_must_be_local_and_plain(tmp_path):
    from beatneat.application import tray_logs

    regular = tmp_path / "file"
    regular.write_bytes(b"")
    for path in (Path("relative"), regular, tmp_path / "..", tmp_path / "missing"):
        with pytest.raises(OSError):
            tray_logs.check_folder(path)
    assert tray_logs.check_folder(tmp_path) == tmp_path


def test_mapped_network_drive_is_refused_before_reading(tmp_path, monkeypatch):
    from beatneat.application import recovery_limit, tray_logs

    monkeypatch.setattr(recovery_limit, "recovery_volume_kind", lambda _: "network")
    with pytest.raises(OSError):
        tray_logs.read_logs(tmp_path)


def test_run_id_or_exact_action_can_only_select_a_known_name(tmp_path):
    from beatneat.application.tray_logs import read_logs

    operation = "library.loudness_tags.audit"
    made_up = "HiddenSong.mp3"
    (tmp_path / "beatneat.jsonl").write_bytes(
        record("workflow_activity", 15, event_type="FAILED", operation_kind=operation)
        + record("desktop_maintenance", 14, event_type="FAILED", action="Checking ReplayGain tags")
        + record("workflow_activity", 13, event_type="FAILED", operation_kind=operation + made_up)
        + record("desktop_maintenance", 12, event_type="FAILED", action=made_up)
    )
    lines = read_logs(tmp_path).lines
    assert [line.summary for line in lines] == [
        "Checking ReplayGain tags failed",
        "Checking ReplayGain tags failed",
        "Job failed",
        "Maintenance failed",
    ]
    assert operation not in repr(lines) and made_up not in repr(lines)
