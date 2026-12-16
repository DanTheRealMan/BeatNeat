"""v0.7.60: failure detail (bounded, path-checked) and the planned-path readiness check."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

import beatneat.filesystem.long_paths as long_paths
from beatneat.application.failure_detail import (
    describe,
    detail_of,
    failure_detail,
    os_error_text,
    validate_failure_document,
)
from beatneat.application.path_readiness import (
    filename_limits,
    planned_path_violations,
    planned_write_paths,
    settings_backup_root,
    settings_max_path,
)
from beatneat.application.write_readiness import (
    WRITE_REFUSAL_REASONS,
    planned_path_refusal,
    readiness_summary,
    write_refusal,
)
from beatneat.config import UserSettings
from beatneat.domain.path_limits import WINDOWS_MAX_PATH


def test_the_detail_names_the_errno_the_message_and_which_path_failed(tmp_path: Path) -> None:
    staged = tmp_path / ".Song.stage.mp3"
    cause = OSError(errno.EINVAL, "Invalid argument", str(staged))
    wrapper = RuntimeError("staging failed")
    wrapper.__cause__ = cause

    detail = failure_detail(
        wrapper, paths={"staged_copy": staged, "source": tmp_path / "Song.mp3"}, step="x"
    )

    assert detail["error_kind"] == "RuntimeError" and detail["step"] == "x"
    os_error = detail["os_error"]
    assert (os_error["kind"], os_error["errno"], os_error["errno_name"]) == (
        "OSError",
        errno.EINVAL,
        "EINVAL",
    )
    assert (os_error["path_role"], os_error["path"]) == ("staged_copy", str(staged))
    assert os_error["name_utf8_bytes"] == len(staged.name)
    validate_failure_document(detail)
    assert "staged copy" in str(describe(detail))


def test_the_deepest_os_error_is_the_cause_not_a_cleanup_error(tmp_path: Path) -> None:
    staged = tmp_path / ".x.stage.mp3"
    original = OSError(errno.ENAMETOOLONG, "File name too long", str(staged))
    cleanup = OSError(errno.EINVAL, "The filename syntax is incorrect", str(staged))
    cleanup.__context__ = original

    detail = failure_detail(cleanup, paths={"staged_copy": staged})

    assert detail["os_error"]["errno"] == errno.ENAMETOOLONG


def test_a_path_outside_the_write_and_a_url_error_record_nothing_sensitive(
    tmp_path: Path,
) -> None:
    foreign = OSError(errno.EACCES, "Permission denied", str(tmp_path / "secret" / "token.txt"))
    detail = failure_detail(foreign, paths={"source": tmp_path / "Song.mp3"}, step="remove_source")
    assert detail["os_error"]["path_role"] is None and "path" not in detail["os_error"]

    url = "https://plex.example/library?X-Plex-Token=abcdef"
    http = HTTPError(url, 401, "Unauthorized", {}, None)  # type: ignore[arg-type]
    assert "os_error" not in failure_detail(http)
    assert "os_error" not in failure_detail(URLError("refused"))


def test_messages_are_bounded_and_the_step_names_the_path_without_a_file_name(
    tmp_path: Path,
) -> None:
    long_message = OSError(errno.EIO, "x" * 1000)
    backup = tmp_path / "backup.mp3"

    detail = failure_detail(long_message, paths={"backup": backup}, step="create_verified_backup")

    assert len(detail["os_error"]["strerror"]) <= 240
    assert detail["os_error"]["path_role"] == "backup"
    assert os_error_text(OSError(errno.ENOSPC, "No space")) == "[Errno 28] No space"


def test_detail_of_finds_a_carried_detail_or_builds_one() -> None:
    carried = RuntimeError("outer")
    inner = RuntimeError("inner")
    inner.detail = {"error_kind": "Inner"}  # type: ignore[attr-defined]
    carried.__cause__ = inner
    assert detail_of(carried) == {"error_kind": "Inner"}
    # 0.8.62: a built detail keeps the error's own words and the plain reason.
    assert detail_of(ValueError("plain")) == {
        "error_kind": "ValueError",
        "message": "plain",
        "reason": "plain",
    }
    assert detail_of(None) is None


@pytest.mark.parametrize(
    "document",
    [
        {"step": "x"},
        {"error_kind": "E", "unexpected": 1},
        {"error_kind": "E", "os_error": {"errno": [1]}},
        {"error_kind": "E", "os_error": {"secret": "x"}},
        {"error_kind": "E", "path_limits": "x"},
        {"error_kind": "E", "staged_copy_left": 3},
    ],
)
def test_a_malformed_failure_document_is_refused(document: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        validate_failure_document(document)


def test_every_path_a_write_creates_is_planned(tmp_path: Path) -> None:
    source = tmp_path / "library" / "Old.mp3"
    target = tmp_path / "library" / "New Folder" / "New.mp3"
    staging = target.parent / ".New.0.stage.mp3"
    backup = tmp_path / "backups" / ("0" * 64) / "Old.mp3"

    planned = planned_write_paths(
        source=source, target=target, staging=staging, backup=backup, exists=lambda _p: False
    )

    roles = [item.role for item in planned]
    assert roles[0] == "target" and planned[0].strict_name is True
    assert "target_folder" in roles and "staged_copy" in roles and "backup" in roles
    for role in (
        "rollback_copy",
        "rollback_copy_temporary",
        "undo_staged_copy",
        "undo_staged_copy_temporary",
        "undo_safety_copy",
        "undo_rollback_copy",
    ):
        assert role in roles
    assert {item.role for item in planned if item.directory} == {"target_folder", "backup_folder"}
    # Copies whose failure is already safe are not checked (module docstring).
    assert not {"interrupted_stage_copy", "case_rename_copy"} & set(roles)


@pytest.mark.skipif(
    os.name != "nt", reason="The name is valid only on NTFS, and only Windows paths have drives."
)
def test_an_in_place_name_and_a_same_drive_backup_keep_their_own_names(tmp_path: Path) -> None:
    name = "\u2019" * 90 + ".mp3"  # 274 UTF-8 bytes: valid only on NTFS
    source = tmp_path / name
    violations = planned_path_violations(
        source=source, target=source, backup_root=tmp_path / "backups", max_path=None
    )
    assert violations == ()
    other_drive = Path("Q:\\Recovery") if tmp_path.drive.upper() != "Q:" else Path("R:\\R")
    cross = planned_path_violations(
        source=source, target=source, backup_root=other_drive, max_path=None
    )
    assert [(item.role, item.limit) for item in cross] == [("backup", "name_utf8_bytes")]


def test_a_new_name_over_255_bytes_is_refused_with_its_paths(tmp_path: Path) -> None:
    source = tmp_path / "Old.mp3"
    target = tmp_path / ("\u2044" * 90 + ".mp3")

    refusal = planned_path_refusal(
        source, target=target, backup_root=tmp_path / "backups", max_path=None
    )

    assert refusal is not None and refusal.reason == "not_writable_path"
    document = refusal.document(source)
    assert document["path_limits"][0]["role"] == "target"
    assert document["path_limits"][0]["limit"] == "name_utf8_bytes"
    assert "Shorten the title or artist" in document["message"]
    assert "not_writable_path" in WRITE_REFUSAL_REASONS
    assert readiness_summary([document]) == {"not_writable_path": 1}


def test_write_refusal_checks_paths_only_with_a_target_and_a_recovery_root(
    tmp_path: Path,
) -> None:
    from beatneat.audio.synthetic_media import write_mp2

    source = write_mp2(tmp_path / "Song.mp3", layer=3, tags={"title": "Song"})
    deep_target = tmp_path / ("d" * 120) / ("e" * 120) / "Song.mp3"

    assert write_refusal(source) is None
    refusal = write_refusal(
        source,
        target=deep_target,
        backup_root=tmp_path / "backups",
        max_path=WINDOWS_MAX_PATH,
    )
    assert refusal is not None and refusal.reason == "not_writable_path"


def test_the_path_length_policy_and_the_renderer_limits_follow_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(long_paths, "process_long_paths_enabled", lambda: False)
    assert settings_max_path(UserSettings()) == WINDOWS_MAX_PATH
    monkeypatch.setattr(long_paths, "process_long_paths_enabled", lambda: True)
    assert settings_max_path(UserSettings()) is None
    assert settings_max_path(UserSettings(path_length_limit="windows_max_path")) == 259
    assert settings_max_path(UserSettings(path_length_limit="long_paths")) is None
    assert settings_max_path(None) is None

    settings = UserSettings(
        filename_max_characters=100,
        filename_max_utf8_bytes=200,
        path_length_limit="windows_max_path",
    )
    limits = filename_limits(settings, Path("C:\\" + "m" * 100))
    assert (limits.filename_characters, limits.filename_utf8_bytes) == (100, 200)
    assert limits.relative_path_characters == WINDOWS_MAX_PATH - 104
    assert filename_limits(settings).relative_path_characters == 240
    assert settings_backup_root(UserSettings()) is None
    assert settings_backup_root(UserSettings(backup_directory=str(tmp_path))) == tmp_path.resolve()


def test_the_settings_are_validated() -> None:
    with pytest.raises(ValueError):
        UserSettings(filename_max_utf8_bytes=256)
    with pytest.raises(ValueError):
        UserSettings(filename_max_characters=20)
    with pytest.raises(ValueError):
        UserSettings(path_length_limit="sometimes")  # type: ignore[arg-type]
