"""Only a selected song and its matching backup copies may be opened."""

import pytest
from tests.unit.automation.test_changed_files import library, song

from beatneat.application import backup_comparison
from beatneat.automation import integrity_operations

__all__ = ["library"]
OP = "library.backup_compare.audit"


def test_selected_backup_checks_no_other_file_or_manifest(library, tmp_path, monkeypatch):
    a = song(library)
    b = song(library, "near.mp3")
    c = song(library, "far.mp3", folder="Other")
    mirror = tmp_path / "copies"
    mirror.mkdir()
    (mirror / a.name).write_bytes(a.read_bytes())
    (mirror / b.name).write_bytes(b"other")
    (mirror / c.name).write_bytes(b"other")
    pairs = [f"{a.parent}={mirror}", f"{c.parent}={mirror}"]
    library.update_settings(
        {"backup_compare_mirror_roots": pairs, "backup_compare_depth": "hashes"}
    )

    def forbidden(*args, **kwargs):
        pytest.fail("A selection must not start a full scan")

    monkeypatch.setattr(backup_comparison, "list_audio", forbidden)
    monkeypatch.setattr(integrity_operations, "load_history", forbidden)
    monkeypatch.setattr(integrity_operations.manifest_check, "latest_report", forbidden)
    result = library.invoke(OP, {"paths": [str(a), str(c)]})
    assert result["listed"] == 2
    assert [item["library_path"] for item in result["rows"]] == [str(c)]
    assert result["counts"]["unchanged"] == 1
    assert not result["clear"] and not result["restore_operation_ids"]
    assert library.invoke(OP, {"paths": [str(a)]})["clear"]
    with pytest.raises(ValueError):
        library.invoke(OP, {"paths": [str(a)], "report_id": result["report_id"]})
    assert library.invoke(OP, {"report_id": result["report_id"]})["rows"] == result["rows"]


def test_selected_backup_never_widens_or_claims_missing_copies(library, tmp_path):
    a = song(library)
    b = song(library, "other.mp3")
    c = song(library, folder="Other")
    mirror = tmp_path / "copies"
    mirror.mkdir()
    (mirror / a.name).write_bytes(a.read_bytes())
    library.update_settings({"backup_compare_mirror_roots": [f"{a.parent}={mirror}"]})
    for bad in ([], [str(a), str(a)], [a.name], [str(a.parent / ".." / a.name)]):
        with pytest.raises(ValueError):
            library.invoke(OP, {"paths": bad})
    with pytest.raises(ValueError):
        library.invoke(OP, {"paths": [str(a)], "manifest_check": True})
    for other in (b, c):
        result = library.invoke(OP, {"paths": [str(a), str(other)]})
        assert not result["clear"]
        assert result["rows"][0]["library_path"] == str(other)
        assert result["rows"][0]["class"] == "not_compared"
    stopped = library.backup_compare_audit(paths=[a], is_cancelled=lambda: True)
    assert stopped["stopped"] and not stopped["clear"]
    assert not library.backup_compare_audit(paths=[b])["clear"]


@pytest.mark.allow_loopback  # Windows event loop for the in-process test clients.
def test_selected_backup_interfaces_keep_the_exact_paths(library, tmp_path, monkeypatch, capsys):
    import json

    from fastapi.testclient import TestClient
    from tests.unit.automation.test_v0751_interrupted_apply_interfaces import _mcp_call

    from beatneat.automation.api import create_api_app
    from beatneat.cli import main
    from beatneat.platform_paths import AppPaths

    a = song(library)
    mirror = tmp_path / "copies"
    mirror.mkdir()
    (mirror / a.name).write_bytes(a.read_bytes())
    (mirror / "extra.mp3").write_bytes(b"absent")
    answer = {"paths": [str(a)], "mirror_roots": [f"{a.parent}={mirror}"]}
    with TestClient(create_api_app(library, api_token="test-token")) as client:
        result = client.post(
            "/v1/library/backup-compare/audit",
            json=answer,
            headers={"Authorization": "Bearer test-token"},
        ).json()
        assert result["clear"] and result["selected_count"] == 1
    assert _mcp_call(library, "library_backup_compare_audit", answer)["clear"]
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: library.paths))
    assert main(["automation", "call", OP, "--input", json.dumps(answer)]) == 0
    assert json.loads(capsys.readouterr().out)["clear"]


def test_selected_backup_does_not_follow_a_link(library, tmp_path, monkeypatch):
    import stat
    from pathlib import Path
    from types import SimpleNamespace

    a = song(library)
    mirror = tmp_path / "copies"
    mirror.mkdir()
    target = mirror / a.name
    original = Path.lstat

    def linked(path, *args, **kwargs):
        if path == target:
            return SimpleNamespace(st_mode=stat.S_IFLNK)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", linked)
    result = library.invoke(OP, {"paths": [str(a)], "mirror_roots": [f"{a.parent}={mirror}"]})
    assert not result["clear"]
    assert result["rows"][0]["problem"] == backup_comparison.LINK
