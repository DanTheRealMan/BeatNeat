"""One explicitly reviewed LRCLIB write through the metadata journal, on synthetic files."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, USLT
from sqlalchemy import select

from beatneat.application import volume_reachability
from beatneat.application.recovery_ledger import forget_recovery_ledger
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.lrclib import LyricsRecord

LYRICS = "The winter wind passed over me\nThe lanterns tipped into the sea"
SYNCED_LYRICS = (
    "[00:01.00]The winter wind passed over me\n[00:02.00]The lanterns tipped into the sea"
)


class StubLyrics:
    def __init__(self) -> None:
        self.lookups: list[dict[str, Any]] = []

    def lyrics_for_tags(self, **signature: Any) -> LyricsRecord:
        self.lookups.append(signature)
        return LyricsRecord(
            9,
            "A Lantern",
            "The Test Ensemble",
            "Winter Sessions",
            3.0,
            False,
            LYRICS,
            synced_lyrics=SYNCED_LYRICS,
        )


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    source = tmp_path / "music" / "a song.mp3"
    source.parent.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["A Lantern"]))
    tags.add(TPE1(encoding=3, text=["The Test Ensemble"]))
    tags.add(TALB(encoding=3, text=["Winter Sessions"]))
    tags.save(source)
    with source.open("ab") as stream:
        stream.write(mpeg_frames(layer=3))
    service.add_root(source.parent)
    service.scan(roots=[source.parent])
    service.update_settings({"backup_directory": str(tmp_path / "recovery")})
    try:
        yield service, source
    finally:
        service.close()


def _enable(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> StubLyrics:
    gateway = StubLyrics()
    monkeypatch.setattr(
        "beatneat.automation.lyrics_operations.create_lrclib_gateway",
        lambda *_args: gateway,
    )
    service.update_settings({"lyrics_lookup": "fill_empty", "online_lookup_enabled": True})
    return gateway


def _preview(service: AutomationService, source: Path) -> dict[str, Any]:
    return service.invoke("review.lyrics.preview", {"path": str(source)})


def _execute(service: AutomationService, source: Path, confirmation_id: str) -> dict[str, Any]:
    return service.invoke(
        "review.lyrics.execute", {"path": str(source), "confirmation_id": confirmation_id}
    )


def test_lyrics_lookup_is_off_by_default(library: tuple[AutomationService, Path]) -> None:
    service, source = library
    before = source.read_bytes()
    with pytest.raises(ValueError, match="Lyrics lookup is off"):
        _preview(service, source)
    assert source.read_bytes() == before


def test_history_undo_only_needs_the_saved_tags(library, monkeypatch):
    service, path = library
    _enable(service, monkeypatch)
    service.update_settings({"backup_strategy": "database_history"})
    before = path.read_bytes()
    preview = _preview(service, path)
    result = _execute(service, path, preview["confirmation_id"])
    assert not Path(result["backup_path"]).exists()
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert path.read_bytes() == before


def test_review_and_apply_have_distinct_authority_and_undo_is_exact(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    gateway = _enable(service, monkeypatch)
    before = source.read_bytes()
    with pytest.raises(ValueError, match="Preview lyrics again"):
        _execute(service, source, "0" * 64)
    preview = _preview(service, source)
    assert preview["lyrics"] == LYRICS
    assert preview["source_url"] == "https://lrclib.net/tracks/9"
    assert source.read_bytes() == before
    with service.session_factory() as session:
        assert session.scalar(select(ReviewDecisionModel)) is None

    result = _execute(service, source, preview["confirmation_id"])

    assert ID3(source)["USLT:LRCLIB:und"].text == LYRICS
    assert result["operation_id"]
    assert Path(result["backup_path"]).read_bytes() == before
    assert len(gateway.lookups) == 1
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).get_latest_decision(source) is None
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert source.read_bytes() == before


def test_setting_change_and_existing_lyrics_stop_a_stale_preview(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    gateway = _enable(service, monkeypatch)
    preview = _preview(service, source)
    service.update_settings({"lyrics_lookup": "off"})
    with pytest.raises(ValueError, match="Lyrics lookup is off"):
        _execute(service, source, preview["confirmation_id"])
    service.update_settings({"lyrics_lookup": "fill_empty"})
    tags = ID3(source)
    tags.add(USLT(encoding=1, lang="und", desc="existing", text="My own lyrics"))
    tags.save(source)
    before = source.read_bytes()
    with pytest.raises(ValueError, match="changed since"):
        _execute(service, source, preview["confirmation_id"])
    service.scan(roots=[source.parent])
    with pytest.raises(ValueError, match="already contain lyrics"):
        _preview(service, source)
    assert source.read_bytes() == before
    assert len(gateway.lookups) == 1


def test_confirmation_binds_provider_provenance(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    _enable(service, monkeypatch)
    preview = _preview(service, source)
    key = str(preview["confirmation_id"])
    before = source.read_bytes()
    with service.session_factory.begin() as session:
        repository = ProviderCacheRepository(session)
        cached = repository.get(provider="lrclib-tag-preview", key=key)
        assert cached is not None
        repository.upsert(
            provider=cached.provider,
            key=key,
            payload=cached.payload | {"record_id": 10},
            expires_at=cached.expires_at,
        )
    with pytest.raises(ValueError, match="Preview lyrics again"):
        _execute(service, source, key)
    assert source.read_bytes() == before


def test_synced_lyrics_companion_is_off_by_default(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    _enable(service, monkeypatch)
    assert service.get_settings()["lyrics_write_lrc"] is False
    preview = _preview(service, source)
    assert preview["sidecar"] is None
    _execute(service, source, preview["confirmation_id"])
    assert not source.with_suffix(".lrc").exists()


def test_reviewed_sync_creates_exact_lrc_and_undo_reverses_it(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    sidecar = source.with_suffix(".lrc")
    original = source.read_bytes()
    preview = _preview(service, source)
    assert preview["sidecar"]["path"] == str(sidecar)
    assert preview["sidecar"]["synced_lyrics"] == SYNCED_LYRICS
    assert not sidecar.exists() and source.read_bytes() == original

    result = _execute(service, source, preview["confirmation_id"])
    assert result["sidecar"]["path"] == str(sidecar)
    assert sidecar.read_bytes() == SYNCED_LYRICS.encode()
    assert ID3(source)["USLT:LRCLIB:und"].text == LYRICS
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert source.read_bytes() == original and not sidecar.exists()


def test_lrc_collision_refuses_the_paired_write_and_keeps_the_owner_file(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, source = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    before = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    preview = _preview(service, source)
    sidecar.write_bytes(b"existing synchronized lyrics")
    with pytest.raises(ValueError, match="already exists"):
        _execute(service, source, preview["confirmation_id"])
    with pytest.raises(ValueError, match="already exists"):
        _preview(service, source)
    assert source.read_bytes() == before
    assert sidecar.read_bytes() == b"existing synchronized lyrics"


def test_lrc_publish_race_leaves_audio_and_the_other_file_unchanged(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import companion_creation

    service, source = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    before = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    preview = _preview(service, source)
    publish = companion_creation._publish_without_replace

    def occupy_before_publish(staging: Path, target: Path) -> None:
        target.write_bytes(b"a new user-owned lyrics file")
        publish(staging, target)

    monkeypatch.setattr(companion_creation, "_publish_without_replace", occupy_before_publish)
    with pytest.raises(ValueError, match="already exists"):
        _execute(service, source, preview["confirmation_id"])
    assert source.read_bytes() == before
    assert sidecar.read_bytes() == b"a new user-owned lyrics file"


def test_restart_retires_exact_sidecar_when_tag_apply_never_started(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationExecutor
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    service, source = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    before = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    preview = _preview(service, source)

    def stop(*_args: object, **_kwargs: object) -> None:
        raise Interrupted()

    monkeypatch.setattr(MetadataMutationExecutor, "apply", stop)
    with pytest.raises(Interrupted):
        _execute(service, source, preview["confirmation_id"])

    assert source.read_bytes() == before and sidecar.read_bytes() == SYNCED_LYRICS.encode()
    with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        recover_media_transactions(service.session_factory)
    assert sidecar.read_bytes() == SYNCED_LYRICS.encode()
    summary = recover_media_transactions(service.session_factory)
    assert summary.companion_creations_examined == 1
    assert source.read_bytes() == before and not sidecar.exists()
    summary = recover_media_transactions(service.session_factory)
    assert summary.companion_creations_examined == 0


def test_changed_created_sidecar_blocks_undo_and_is_preserved(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError

    service, source = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    preview = _preview(service, source)
    result = _execute(service, source, preview["confirmation_id"])
    written = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"new user-reviewed content")

    with pytest.raises(MetadataMutationError, match="changed"):
        service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert source.read_bytes() == written
    assert sidecar.read_bytes() == b"new user-reviewed content"


def test_album_lyrics_batch_previews_exact_writes_and_has_one_undo(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    service, first = library
    gateway = _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    second = first.with_name("another song.mp3")
    kept = first.with_name("keep my words.mp3")
    outside = first.with_name("other album.mp3")
    for path in (second, kept, outside):
        path.write_bytes(first.read_bytes())
    tags = ID3(kept)
    tags.add(USLT(encoding=1, lang="und", desc="existing", text="My own lyrics"))
    tags.save(kept)
    tags = ID3(outside)
    tags.add(TALB(encoding=3, text=["Autumn Sessions"]))
    tags.save(outside)
    service.scan(roots=[first.parent])
    originals = {path: path.read_bytes() for path in (first, second, kept, outside)}

    run = service.invoke(
        "library.lyrics.batch.lookup",
        {"scope": {"album": "Winter Sessions", "album_artist": "The Test Ensemble"}},
    )
    run = service.get_operation_run(run["run_id"], wait_seconds=10)
    assert run["status"] == "completed"
    assert run["result"]["batch_count"] == 1
    assert run["result"]["examined"] == 3
    assert len(gateway.lookups) == 2
    batch = {"run_id": run["run_id"], "batch": 1}
    preview = service.invoke("library.lyrics.batch.preview", batch)
    assert {item["path"] for item in preview["items"]} == {str(first), str(second)}
    assert all(item["lyrics"] == LYRICS for item in preview["items"])
    assert all(item["sidecar"]["synced_lyrics"] == SYNCED_LYRICS for item in preview["items"])
    assert all(path.read_bytes() == original for path, original in originals.items())

    with pytest.raises(ValueError, match="preview"):
        service.invoke("library.lyrics.batch.execute", batch | {"confirmation_id": "0" * 64})
    result = service.invoke(
        "library.lyrics.batch.execute", batch | {"confirmation_id": preview["confirmation_id"]}
    )
    for path in (first, second):
        assert ID3(path)["USLT:LRCLIB:und"].text == LYRICS
        assert path.with_suffix(".lrc").read_bytes() == SYNCED_LYRICS.encode()
    assert all(path.read_bytes() == originals[path] for path in (kept, outside))

    sessions = service.session_factory
    events = BulkFileTransactionEventStore(sessions).load_transaction(result["operation_id"])
    assert FileTransactionEventStore(sessions).latest_undoable_apply() is None
    for member in events[0].payload["member_operation_ids"]:
        with pytest.raises(MetadataMutationError, match="whole lyrics batch"):
            service.invoke("review.undo", {"operation_id": member})

    service.invoke("review.bulk_undo", {"operation_id": result["operation_id"]})
    assert all(path.read_bytes() == original for path, original in originals.items())
    assert all(not path.with_suffix(".lrc").exists() for path in originals)


@pytest.mark.parametrize("stop", [False, True], ids=["pause", "stop"])
def test_lyrics_lookup_continue_keeps_completed_work_and_scope(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch, stop: bool
) -> None:
    from threading import Event

    from beatneat.providers.http import ProviderHttpError

    service, first = library
    gateway = _enable(service, monkeypatch)
    second = first.with_name("second.mp3")
    second.write_bytes(first.read_bytes())
    service.scan(roots=[first.parent])
    service.operation_runs.background = True
    entered, release = Event(), Event()
    original_lookup = gateway.lyrics_for_tags

    def lookup(**signature: Any) -> LyricsRecord:
        result = original_lookup(**signature)
        if len(gateway.lookups) == 2:
            entered.set()
            assert release.wait(10)
            assert signature["is_cancelled"]()
            raise ProviderHttpError(
                "Synthetic provider was cancelled", status=None, retryable=False
            )
        return result

    monkeypatch.setattr(gateway, "lyrics_for_tags", lookup)
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    run_id = run["run_id"]
    try:
        assert entered.wait(10)
        control = service.stop_operation_run if stop else service.pause_operation_run
        control(run_id)
    finally:
        release.set()
    paused = service.get_operation_run(run_id, wait_seconds=10)
    assert paused["status"] == "paused", paused
    assert paused["result"]["examined"] == 1
    with pytest.raises(ValueError, match="original lyrics scope"):
        service.resume_operation_run(run_id, arguments={"scope": {"album": "Changed"}})
    added = first.with_name("added after pause.mp3")
    added.write_bytes(first.read_bytes())
    service.scan(roots=[first.parent])

    service.resume_operation_run(run_id)
    completed = service.get_operation_run(run_id, wait_seconds=10)
    assert completed["status"] == "completed", completed
    assert completed["result"]["matched"] == 2
    assert len(gateway.lookups) == 3
    preview = service.invoke("library.lyrics.batch.preview", {"run_id": run_id, "batch": 1})
    assert {item["path"] for item in preview["items"]} == {str(first), str(second)}
    assert first.read_bytes() == second.read_bytes() == added.read_bytes()


@pytest.mark.parametrize(
    "reason", ["lyrics_provider_unavailable", "lookups_off", "settings_unreadable"]
)
def test_lyrics_lookup_pauses_on_provider_rate_limit_and_continues(
    library: tuple[AutomationService, Path],
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    from beatneat.application.lookup_consent import SettingsUnreadableError
    from beatneat.providers.http import ProviderHttpError
    from beatneat.providers.outgoing import LOOKUPS_OFF, NotSentError

    service, first = library
    gateway = _enable(service, monkeypatch)
    second = first.with_name("second.mp3")
    second.write_bytes(first.read_bytes())
    service.scan(roots=[first.parent])
    original_lookup = gateway.lyrics_for_tags

    def limited(**signature: Any) -> LyricsRecord:
        result = original_lookup(**signature)
        if len(gateway.lookups) == 1 and reason == "lookups_off":
            raise NotSentError(LOOKUPS_OFF)
        if len(gateway.lookups) == 1 and reason == "settings_unreadable":
            raise SettingsUnreadableError
        if len(gateway.lookups) == 1:
            raise ProviderHttpError(
                "Synthetic cooldown", status=429, retryable=False, rate_limited=True
            )
        return result

    monkeypatch.setattr(gateway, "lyrics_for_tags", limited)
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    assert run["status"] == "paused"
    assert run["stop_reason"] == reason
    assert len(gateway.lookups) == 1
    assert run["result"]["examined"] == 0
    resumed = service.resume_operation_run(run["run_id"])
    assert resumed["status"] == "completed"
    assert resumed["result"]["matched"] == 2


def test_unreviewed_file_or_edited_sidecar_refuses_entire_lyrics_batch(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.companion_files import CompanionFileError

    service, first = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    second = first.with_name("second.mp3")
    first_before = first.read_bytes()
    second.write_bytes(first_before)
    service.scan(roots=[first.parent])
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    batch = {"run_id": run["run_id"], "batch": 1}
    preview = service.invoke("library.lyrics.batch.preview", batch)
    arguments = batch | {"confirmation_id": preview["confirmation_id"]}

    sidecar = second.with_suffix(".lrc")
    sidecar.write_bytes(b"user's lyrics")
    with pytest.raises(ValueError, match="already exists"):
        service.invoke("library.lyrics.batch.execute", arguments)
    assert first.read_bytes() == second.read_bytes() == first_before
    assert not first.with_suffix(".lrc").exists()
    assert sidecar.read_bytes() == b"user's lyrics"
    assert service.invoke("review.decisions.list", {"limit": 10})["items"] == []
    sidecar.unlink()

    result = service.invoke("library.lyrics.batch.execute", arguments)
    first_sidecar = first.with_suffix(".lrc")
    first_sidecar.write_bytes(b"edited after Apply")
    with pytest.raises(CompanionFileError, match="changed"):
        service.invoke("review.bulk_undo", {"operation_id": result["operation_id"]})
    assert first_sidecar.read_bytes() == b"edited after Apply"
    assert sidecar.read_bytes() == SYNCED_LYRICS.encode()
    assert all(ID3(path)["USLT:LRCLIB:und"].text == LYRICS for path in (first, second))


def test_batch_rolls_back_previous_track_and_sidecar_on_publish_race(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import companion_creation
    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError

    service, first = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    second = first.with_name("second.mp3")
    original = first.read_bytes()
    second.write_bytes(original)
    service.scan(roots=[first.parent])
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    batch = {"run_id": run["run_id"], "batch": 1}
    preview = service.invoke("library.lyrics.batch.preview", batch)
    arguments = batch | {"confirmation_id": preview["confirmation_id"]}
    target = second.with_suffix(".lrc")
    publish = companion_creation._publish_without_replace

    def race(staged: Path, destination: Path) -> None:
        if destination == target:
            assert ID3(first)["USLT:LRCLIB:und"].text == LYRICS
            destination.write_bytes(b"someone else's lyrics")
        publish(staged, destination)

    monkeypatch.setattr(companion_creation, "_publish_without_replace", race)
    with pytest.raises(BulkMetadataMutationError) as failure:
        service.invoke("library.lyrics.batch.execute", arguments)
    assert failure.value.compensated
    assert first.read_bytes() == second.read_bytes() == original
    assert not first.with_suffix(".lrc").exists()
    assert target.read_bytes() == b"someone else's lyrics"


def test_library_batches_skip_existing_synced_files_and_undo_a_singleton(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, first = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    second = first.with_name("kept.mp3")
    original = first.read_bytes()
    second.write_bytes(original)
    kept = second.with_suffix(".lrc")
    kept.write_bytes(b"my synchronized lyrics")
    service.scan(roots=[first.parent])

    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    assert run["result"]["skipped"] == 1
    batch = {"run_id": run["run_id"], "batch": 1}
    preview = service.invoke("library.lyrics.batch.preview", batch)
    assert [item["path"] for item in preview["items"]] == [str(first)]
    result = service.invoke(
        "library.lyrics.batch.execute", batch | {"confirmation_id": preview["confirmation_id"]}
    )
    assert result["undo_operation"] == "review.undo"
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert first.read_bytes() == second.read_bytes() == original
    assert not first.with_suffix(".lrc").exists()
    assert kept.read_bytes() == b"my synchronized lyrics"


@pytest.mark.allow_loopback
def test_lyrics_batches_cross_http_cli_and_mcp(
    library: tuple[AutomationService, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio
    import json

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.cli import main

    service, first = library
    _enable(service, monkeypatch)
    monkeypatch.setattr("beatneat.automation.lyrics_batch._BATCH_SIZE", 2)
    originals = {first: first.read_bytes()}
    for name in ("second.mp3", "third.mp3"):
        path = first.with_name(name)
        path.write_bytes(originals[first])
        originals[path] = originals[first]
    service.scan(roots=[first.parent])
    with TestClient(create_api_app(service, api_token="synthetic-test-fixture")) as client:
        response = client.post(
            "/v1/library/lyrics/batch/lookup",
            json={"scope": {"library": True}},
            headers={"Authorization": "Bearer synthetic-test-fixture"},
        )
        assert response.status_code == 200, response.text
        run = service.get_operation_run(response.json()["run_id"], wait_seconds=10)
    assert run["status"] == "completed", run
    assert run["result"]["batch_count"] == 2

    batch = {"run_id": run["run_id"], "batch": 1}
    second_batch = service.invoke("library.lyrics.batch.preview", batch | {"batch": 2})
    assert len(second_batch["items"]) == 1
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: service.paths))
    capsys.readouterr()
    assert (
        main(["automation", "call", "library.lyrics.batch.preview", "--input", json.dumps(batch)])
        == 0
    )
    preview = json.loads(capsys.readouterr().out)
    assert len(preview["items"]) == 2
    # each `automation call` is its own process: this one's closed recovery figures go with it
    forget_recovery_ledger()
    written_paths = {Path(item["path"]) for item in preview["items"]}
    assert all(path.read_bytes() == original for path, original in originals.items())

    async def execute() -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as mcp:
            reply = await mcp.call_tool(
                "library_lyrics_batch_execute",
                batch | {"confirmation_id": preview["confirmation_id"]},
            )
            assert reply.is_error is False, reply
            return json.loads(getattr(reply.content[0], "text", ""))

    result = asyncio.run(execute())
    assert result["undo_operation"] == "review.bulk_undo"
    assert all(ID3(path)["USLT:LRCLIB:und"].text == LYRICS for path in written_paths)
    assert all(path.read_bytes() == originals[path] for path in originals.keys() - written_paths)


def test_startup_recovers_synced_files_whose_audio_batch_committed(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from beatneat.application.companion_creation import CompanionCreationService
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore

    class Interrupted(BaseException):
        pass

    service, first = library
    _enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    second = first.with_name("second.mp3")
    old_bytes = first.read_bytes()
    second.write_bytes(old_bytes)
    service.scan(roots=[first.parent])
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    batch = {"run_id": run["run_id"], "batch": 1}
    preview = service.invoke("library.lyrics.batch.preview", batch)
    arguments = batch | {"confirmation_id": preview["confirmation_id"]}
    finish = CompanionCreationService.finish

    def interrupt(companions, event):
        if json.loads(event.plan_document)["target"] == str(second.with_suffix(".lrc")):
            raise Interrupted()
        finish(companions, event)

    with monkeypatch.context() as patch:
        patch.setattr(CompanionCreationService, "finish", interrupt)
        with pytest.raises(Interrupted):
            service.invoke("library.lyrics.batch.execute", arguments)

    sessions = service.session_factory
    journal = BulkFileTransactionEventStore(sessions)
    (pending,) = journal.list_incomplete()
    assert pending.event_type == "MEMBER_COMMITTED"
    recover_media_transactions(sessions)
    assert journal.load_transaction(pending.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
    assert all(
        path.with_suffix(".lrc").read_bytes() == SYNCED_LYRICS.encode() for path in (first, second)
    )
    service.invoke("review.bulk_undo", {"operation_id": pending.operation_id})
    assert first.read_bytes() == second.read_bytes() == old_bytes
    assert all(not path.with_suffix(".lrc").exists() for path in (first, second))


def test_expired_lookup_checkpoint_cannot_expand_the_continued_scope(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from beatneat.providers.http import ProviderHttpError

    service, first = library
    gateway = _enable(service, monkeypatch)
    original_lookup = gateway.lyrics_for_tags

    def limited(**signature: Any) -> LyricsRecord:
        result = original_lookup(**signature)
        if len(gateway.lookups) == 1:
            raise ProviderHttpError(
                "Synthetic cooldown", status=429, retryable=False, rate_limited=True
            )
        return result

    monkeypatch.setattr(gateway, "lyrics_for_tags", limited)
    run = service.invoke("library.lyrics.batch.lookup", {"scope": {"library": True}})
    assert run["status"] == "paused"
    lookup_id = run["arguments"]["_lookup_id"]
    with service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        state = cache.get(provider="lrclib-batch-checkpoints", key=lookup_id)
        assert state is not None
        cache.upsert(
            provider=state.provider,
            key=lookup_id,
            payload=state.payload,
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    first.with_name("added after checkpoint.mp3").write_bytes(first.read_bytes())
    service.scan(roots=[first.parent])

    continued = service.resume_operation_run(run["run_id"])
    assert continued["status"] == "failed", continued
    assert "checkpoint expired" in continued["error"]["message"]
    assert len(gateway.lookups) == 1
