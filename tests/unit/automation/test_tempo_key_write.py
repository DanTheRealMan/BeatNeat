"""Exercise exact musical-tag confirmation, projection and Undo on synthetic media."""

import asyncio
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TBPM

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio import quality_analysis, tempo_signal
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tags")
    estimate = tempo_signal.TempoKeyMeasurement("measured", 123.7, "F# minor", 45.0)
    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", lambda _path, **_options: estimate)
    service = AutomationService.open(seeded.app_paths)
    try:
        yield service, seeded
    finally:
        service.close()


def _preview(service: AutomationService, path: Path, **arguments: object) -> dict[str, Any]:
    return service.invoke("library.tempo_key.preview", {"path": str(path), **arguments})


def _execute(service: AutomationService, path: Path, confirmation_id: str) -> dict[str, Any]:
    return service.invoke(
        "library.tempo_key.execute", {"path": str(path), "confirmation_id": confirmation_id}
    )


def test_history_undo_only_needs_the_saved_tags(library, monkeypatch):
    service, seeded = library
    path = seeded.source_path
    service.update_settings({"backup_strategy": "database_history"})
    before = path.read_bytes()
    preview = _preview(service, path)
    result = _execute(service, path, preview["confirmation_id"])
    assert not Path(result["backup_path"]).exists()
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert path.read_bytes() == before


def test_preview_survives_restart_and_apply_has_exact_backup_and_undo(
    library: tuple[AutomationService, UatSeedResult],
) -> None:
    service, seeded = library
    path = seeded.source_path
    original_bytes = path.read_bytes()
    original_tags = ID3(path)
    with service.session_factory() as session:
        original_decision = IdentificationReviewRepository(session).get_latest_decision(path)
    preview = _preview(service, path)
    assert preview["status"] == "ready"
    assert preview["current"] == {}
    assert preview["proposed"] == {"bpm": 124, "initial_key": "F#m"}
    assert path.read_bytes() == original_bytes
    assert not Path(preview["backup_path"]).exists()

    restarted = AutomationService.open(seeded.app_paths)
    try:
        result = _execute(restarted, path, preview["confirmation_id"])
        assert result["status"] == "written"
        assert result["backup_path"] == preview["backup_path"]
        assert Path(result["backup_path"]).read_bytes() == original_bytes
        assert read_musical_tags(path) == {"bpm": ("124",), "initial_key": ("F#m",)}
        other = {key: frame for key, frame in ID3(path).items() if key not in {"TBPM", "TKEY"}}
        assert other == dict(original_tags)
        with restarted.session_factory() as session:
            assert IdentificationReviewRepository(session).get_latest_decision(path) == (
                original_decision
            )

        restarted.invoke("review.undo", {"operation_id": result["operation_id"]})
        assert path.read_bytes() == original_bytes
        with pytest.raises(ValueError, match="already confirmed"):
            _execute(restarted, path, preview["confirmation_id"])
    finally:
        restarted.close()


def test_missing_superseded_changed_and_corrupt_confirmation_are_refused(
    library: tuple[AutomationService, UatSeedResult],
) -> None:
    service, seeded = library
    path = seeded.source_path
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Preview BPM and key again"):
        _execute(service, path, "0" * 64)
    with pytest.raises(ValueError, match="changed since measurement"):
        _preview(service, path, expected_sha256="0" * 64)
    old = _preview(service, path)["confirmation_id"]
    preview = _preview(service, path)
    confirmation = preview["confirmation_id"]
    assert old != confirmation
    with pytest.raises(ValueError, match="Preview BPM and key again"):
        _execute(service, path, old)

    service.update_settings({"field_policy_bpm": "never_change"})
    with pytest.raises(ValueError, match="Preview BPM and key again"):
        _execute(service, path, confirmation)
    service.update_settings({"field_policy_bpm": "fill_if_empty"})

    with service.session_factory.begin() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        cache = ProviderCacheRepository(session)
        key = str(record.id)
        entry = cache.get(provider="musical-tag-preview", key=key)
        assert entry is not None
        cache.upsert(
            provider=entry.provider,
            key=key,
            payload=entry.payload | {"current": {"bpm": ["10"]}},
            expires_at=entry.expires_at,
        )
    with pytest.raises(ValueError, match="Preview BPM and key again"):
        _execute(service, path, confirmation)
    assert not Path(preview["backup_path"]).exists()
    assert path.read_bytes() == original


def test_changed_file_and_expired_confirmation_never_start_writes(
    library: tuple[AutomationService, UatSeedResult], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded = library
    path = seeded.source_path
    preview = _preview(service, path)
    tags = ID3(path)
    tags.add(TBPM(encoding=3, text=["93"]))
    tags.save(path)
    changed = path.read_bytes()
    with pytest.raises(ValueError, match="changed since"):
        _execute(service, path, preview["confirmation_id"])
    assert path.read_bytes() == changed
    service.scan(roots=[path.parent])
    monkeypatch.setattr(
        "beatneat.automation.tempo_key_operations._PREVIEW_LIFETIME", timedelta(seconds=-1)
    )
    expired = _preview(service, path)
    assert expired["current"] == {"bpm": ["93"]}
    assert expired["proposed"] == {"initial_key": "F#m"}
    with pytest.raises(ValueError, match="Preview BPM and key again"):
        _execute(service, path, expired["confirmation_id"])
    assert path.read_bytes() == changed
    assert not Path(expired["backup_path"]).exists()


def test_interruption_after_durable_approval_requires_a_new_preview(
    library: tuple[AutomationService, UatSeedResult], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationExecutor

    class Interrupted(BaseException):
        pass

    def interrupt(*_args: object, **_kwargs: object) -> None:
        raise Interrupted

    service, seeded = library
    path = seeded.source_path
    original = path.read_bytes()
    preview = _preview(service, path)
    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", interrupt)
        with pytest.raises(Interrupted):
            _execute(service, path, preview["confirmation_id"])
    assert path.read_bytes() == original
    assert not Path(preview["backup_path"]).exists()
    with pytest.raises(ValueError, match="already confirmed"):
        _execute(service, path, preview["confirmation_id"])
    fresh = _preview(service, path)
    assert _execute(service, path, fresh["confirmation_id"])["status"] == "written"


def test_read_only_desktop_can_measure_but_cannot_authorize_a_write(
    library: tuple[AutomationService, UatSeedResult],
) -> None:
    service, seeded = library
    path = seeded.source_path
    before = path.read_bytes()
    preview = _preview(service, path)
    service.derived_writes_gate = lambda: False

    assert service.invoke("library.tempo_key.measure", {"path": str(path)})["status"] == "measured"
    with pytest.raises(ValueError, match="writer must be ready"):
        _preview(service, path)
    with pytest.raises(ValueError, match="writer must be ready"):
        _execute(service, path, preview["confirmation_id"])
    assert path.read_bytes() == before


def test_two_confirmations_racing_can_commit_only_once(
    library: tuple[AutomationService, UatSeedResult], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.tempo_key_operations import TempoKeyOperations

    service, seeded = library
    path = seeded.source_path
    preview = _preview(service, path)
    barrier = Barrier(2, timeout=10)
    approve = TempoKeyOperations._approve

    def simultaneous(operations: TempoKeyOperations, *arguments: Any) -> Any:
        barrier.wait()
        return approve(operations, *arguments)

    monkeypatch.setattr(TempoKeyOperations, "_approve", simultaneous)

    def execute() -> str:
        try:
            return str(_execute(service, path, preview["confirmation_id"])["status"])
        except ValueError as error:
            assert "already confirmed" in str(error)
            return "refused"

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(lambda _: execute(), range(2))) == ["refused", "written"]


@pytest.mark.allow_loopback
def test_preview_and_execute_share_authority_across_http_mcp_and_cli(
    library: tuple[AutomationService, UatSeedResult],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    service, seeded = library
    path = seeded.source_path
    before = path.read_bytes()
    request = {"path": str(path)}
    token = "fixture-tempo-key-write"
    with TestClient(create_api_app(service, api_token=token)) as client:
        preview = client.post(
            "/v1/library/tempo-key/preview",
            json=request,
            headers={"Authorization": f"Bearer {token}"},
        )
    assert preview.status_code == 200
    assert path.read_bytes() == before
    request["confirmation_id"] = preview.json()["confirmation_id"]

    async def apply() -> str:
        async with Client(create_mcp_server(service)) as mcp:
            reply = await mcp.call_tool("library_tempo_key_execute", request)
            assert reply.is_error is False
            result = json.loads(getattr(reply.content[0], "text", ""))
            assert result["written"] == {"bpm": 124, "initial_key": "F#m"}
            return str(result["operation_id"])

    operation_id = asyncio.run(apply())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seeded.app_paths))
    capsys.readouterr()
    undo = json.dumps({"operation_id": operation_id})
    assert main(["automation", "call", "review.undo", "--input", undo]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["operation_id"] != operation_id
    assert path.read_bytes() == before
