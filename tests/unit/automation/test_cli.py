import json
from pathlib import Path

from beatneat.cli import main
from beatneat.config import AppPaths


def test_cli_capabilities_json_uses_automation_service(
    tmp_path: Path, capsys: object, monkeypatch: object
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert main(["automation", "capabilities", "--json"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["interface_version"] == "v1"
    operations = {item["name"]: item for item in payload["operations"]}
    assert "rescan" in operations["library.scan"]["summary"].lower()
    assert (
        "scan alone does not prove integrity"
        in operations["library.integrity_audit"]["summary"].lower()
    )
    assert "original album release date" in operations["library.deep_research"]["summary"].lower()
    assert "filename-only fallback" in operations["library.deep_research"]["summary"].lower()
    assert "album date" in operations["review.apply.preview"]["summary"].lower()
    assert "legacy invalid track/disc" in operations["review.apply.preview"]["summary"].lower()
    assert (
        "flat formats keep the current folder"
        in operations["library.rename.preview"]["summary"].lower()
    )
    assert "legacy invalid track/disc" in operations["library.rename.preview"]["summary"].lower()
    desktop_only = {item["name"] for item in payload["desktop_only_interactions"]}
    assert "settings.search_navigation" in desktop_only
    assert "library.audio.open_default_player" in desktop_only
    assert "review.current_artwork.open_viewer" in desktop_only
    assert "review.selection.atomic_refresh" in desktop_only
    assert "projection" in operations["history.recovery_attention"]["summary"].lower()
    assert operations["history.recovery_attention.reconcile"]["mutates_media"] is False
    assert operations["review.proposal_quality.audit"]["mutates_media"] is False


def test_cli_call_accepts_bounded_json_input_file(
    tmp_path: Path, capsys: object, monkeypatch: object
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "operation.json"
    request.write_text('{"limit":5}', encoding="utf-8")

    assert (
        main(
            [
                "automation",
                "call",
                "library.inventory.list",
                "--input-file",
                str(request),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["limit"] == 5


def test_cli_exposes_read_only_recovery_attention_report(
    tmp_path: Path, capsys: object, monkeypatch: object
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert main(["automation", "call", "history.recovery_attention"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "count": 0,
        "items": [],
        "marked_resolved": [],
        "media_changed": False,
        "projection_blocked": 0,
        "recovery_required": 0,
    }
