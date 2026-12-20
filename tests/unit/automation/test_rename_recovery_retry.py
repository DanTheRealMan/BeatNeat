"""A user retry is limited to a previously deferred writer operation."""

import json

import pytest
from fastapi.testclient import TestClient
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.automation.test_v0751_interrupted_apply_interfaces import _mcp_call

from beatneat.application import filename_rename as rename
from beatneat.application import volume_reachability
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.filename_rename_repository import FilenameRenameEventStore

pytestmark = pytest.mark.allow_loopback
OPERATION = "history.file_recovery.retry"


@pytest.mark.parametrize("location", ["source", "target", "stage", "companion", "unrelated"])
def test_waiting_path_guard_before_a_confirmed_write(pending, monkeypatch, location):
    from beatneat.application.filename_playlist_recovery import guard_rename_paths

    service, op, source, target, _ = pending
    _defer(service, monkeypatch)
    calls = []
    monkeypatch.setattr(
        volume_reachability,
        "volume_answers",
        lambda root, **kwargs: calls.append((root, kwargs["timeout"])) or False,
    )
    other = source.parent / "other.mp3"
    paths = {
        "source": source,
        "target": target,
        "stage": rename.rename_stage(target, op, album_copy=False),
        "companion": source.with_suffix(".lrc"),
        "unrelated": other,
    }
    if location == "unrelated":
        guard_rename_paths(service.session_factory, (other,))
        assert not calls
    else:
        for _ in range(2):  # the second write remembers that the drive was away
            with pytest.raises(ValueError, match=r"interrupted Rename.*waiting"):
                guard_rename_paths(service.session_factory, (paths[location],))
        assert len(calls) == 1 and 0 < calls[0][1] <= 0.1
    assert source.read_bytes() == target.read_bytes()


def test_different_volume_does_not_probe_a_waiting_rename(pending, monkeypatch):
    from beatneat.application.filename_playlist_recovery import guard_rename_paths

    service, _, source, target, _ = pending
    _defer(service, monkeypatch)
    other = source.parent / "elsewhere.mp3"
    monkeypatch.setattr(
        volume_reachability, "volume_roots", lambda paths: [other] if other in paths else [source]
    )
    monkeypatch.setattr(
        volume_reachability, "volume_answers", lambda *args, **kwargs: pytest.fail("other drive")
    )
    guard_rename_paths(service.session_factory, (other,))
    assert source.read_bytes() == target.read_bytes()


def test_waiting_rename_prevents_a_library_removal(pending, monkeypatch, tmp_path):
    from beatneat.application.duplicate_recycle import (
        DuplicateRecycleError,
        RecoverableFileRemovalService,
    )

    service, _, source, target, _ = pending
    _defer(service, monkeypatch)
    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *args, **kwargs: False)
    with pytest.raises(DuplicateRecycleError, match=r"interrupted Rename.*waiting"):
        RecoverableFileRemovalService(service.session_factory).remove(
            path=source, recovery_directory=tmp_path / "recovery"
        )
    assert source.read_bytes() == target.read_bytes()


@pytest.mark.parametrize("kind", ["tag", "cover", "leveling", "repair"])
def test_confirmed_writers_stop_on_a_waiting_rename(pending, monkeypatch, tmp_path, kind):
    from pathlib import PureWindowsPath

    from tests.unit.application import test_artwork_mutation as art
    from tests.unit.application import test_metadata_mutation as tags

    from beatneat.application.format_conversion_transactions import FormatConversionTransactions

    service, _, source, target, _ = pending
    _defer(service, monkeypatch)
    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *args, **kwargs: False)
    factory = service.session_factory
    backup = tmp_path / "other-backups"
    reason = r"interrupted Rename.*waiting"
    if kind == "tag":
        store = tags.FileTransactionEventStore(factory)
        manifest = tags.build_mutation_manifest(
            decision_id=tags._decision_id("decision-1"),
            source=tags._identity(source),
            managed_values=tags._managed_values(),
            library_root=source.parent,
            target_relative_path=PureWindowsPath(source.name),
            backup_root=backup,
        )
        tags._approve_manifest(store, manifest)
        with pytest.raises(tags.MetadataMutationError, match=reason):
            tags.MetadataMutationExecutor(event_store=store).apply(
                manifest=manifest,
                authorization=tags.MutationAuthorization(
                    manifest.manifest_id, True, False, "candidate-1"
                ),
            )
    elif kind == "cover":
        executor, proof, authority, _ = art._authorized_executor(
            tmp_path, source, store=art.ArtworkTransactionEventStore(factory)
        )
        with pytest.raises(art.ArtworkMutationError, match=reason):
            executor.apply(
                source=source,
                artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
                backup_directory=backup,
                provenance=proof,
                authorization=authority,
            )
    elif kind == "leveling":
        with pytest.raises(ValueError, match=reason):
            FormatConversionTransactions(factory).begin_leveling(
                tags._identity(source),
                source,
                recovery_root=backup,
                run_id="4" * 32,
                operation_id="5" * 32,
            )
    else:
        result = service._repair_truncated_frame(source)
        assert result["outcome"] == "failed" and "interrupted Rename" in result["message"]
    assert source.read_bytes() == target.read_bytes()
    assert not backup.exists()


@pytest.fixture
def pending(tmp_path, monkeypatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retry", media_format="flac")
    service = AutomationService.open(seed.app_paths)
    factory = service.session_factory
    source = _seed_track(factory, tmp_path / "music")
    source.with_suffix(".lrc").write_bytes(b"synthetic lyrics")
    writer = rename.FilenameRenameService(factory)
    plan = writer.preview(
        (source,),
        naming_template="{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    target = plan.members[0].target_path

    def cut(*args, **kwargs):
        raise SystemExit("cut")

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_remove_verified_source", cut)
        with pytest.raises(SystemExit):
            writer.execute(plan, confirmation_id=plan.plan_id)
    (event,) = FilenameRenameEventStore(factory).list_incomplete()
    try:
        yield service, event.operation_id, source, target, seed.app_paths
    finally:
        service.close()


def _defer(service, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *args, **kw: False)
        recover_interrupted_filename_playlists(service.session_factory)


def test_a_locked_file_mid_rename_keeps_both_copies_and_the_same_receipt(pending, monkeypatch):
    from beatneat.application import filename_recovery
    from beatneat.db.pending_file_recovery import pending_recoveries

    service, op, source, target, _ = pending
    factory = service.session_factory
    original = source.read_bytes()
    read = filename_recovery.capture_file_identity

    def fail_on_second_name(path):
        if path == target:
            raise PermissionError("busy")
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(filename_recovery, "capture_file_identity", fail_on_second_name)
        recover_interrupted_filename_playlists(factory)
        (item,) = pending_recoveries(factory)
        assert item.family == "rename" and item.operation_id == op
        assert service.invoke(OPERATION, {"operation_id": op})["outcome"] == "waiting"
        assert pending_recoveries(factory) == (item,)
        assert source.read_bytes() == target.read_bytes() == original
    assert service.invoke(OPERATION, {"operation_id": op})["outcome"] == "rolled_back"
    assert not pending_recoveries(factory)
    assert source.read_bytes() == original and not target.exists()


def test_retry_never_claims_a_running_or_unrelated_operation(pending, monkeypatch):
    service, op, source, target, _ = pending
    capability = next(c for c in _CAPABILITIES if c.name == OPERATION)
    assert capability.mutates_database and capability.mutates_media
    assert capability.confirmation == "operation_id"
    with pytest.raises(ValueError, match="waiting"):
        service.invoke(OPERATION, {"operation_id": op})
    _defer(service, monkeypatch)
    with pytest.raises(ValueError, match="waiting"):
        service.invoke(OPERATION, {"operation_id": "a" * 32})
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: False)
    with pytest.raises(ValueError, match="writer"):
        service.invoke(OPERATION, {"operation_id": op})
    assert target.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("route", ["api", "mcp", "cli"])
def test_retry_deferred_rename_only_once_through_shared_routes(pending, monkeypatch, capsys, route):
    service, op, source, target, paths = pending
    _defer(service, monkeypatch)
    entry = {"operation_id": op}
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *args, **kw: False)
        assert service.invoke(OPERATION, entry)["outcome"] == "waiting"
    assert source.read_bytes() == target.read_bytes()
    if route == "api":
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            path = "/v1/history/file-recovery/retry"
            assert client.post(path, json=entry).status_code in (401, 403)
            response = client.post(path, json=entry, headers={"Authorization": "Bearer test-token"})
            assert response.status_code == 200
            result = response.json()
    elif route == "mcp":
        result = _mcp_call(service, "history_file_recovery_retry", entry)
    else:
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
        assert main(["automation", "call", OPERATION, "--input", json.dumps(entry)]) == 0
        result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "rolled_back" and result["operation_id"] == op
    assert source.is_file() and not target.exists()
    with pytest.raises(ValueError, match="waiting"):
        service.invoke(OPERATION, entry)
