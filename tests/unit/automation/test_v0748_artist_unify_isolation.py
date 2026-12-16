"""0.7.48: one unwritable file never sinks an artist-name unification.

Example: a first pilot of ``library.artist_names.unify.execute`` (202 files of
k:bachmanturneroverdrive, k:bjthomas, k:eagles and k:blink182) returned HTTP 500. The ID3 writer
refused ``Journey/[2001] Arrival/02 - All The Way.mp3`` ("not a verified MPEG Layer III stream"),
the bulk transaction restored every file it had written and the error left ``execute`` unhandled.

Now the preview refuses such a file (read-only write readiness), and when a file still fails at
write time the batch is written again without it (bounded), the result is structured
(``partial``/``failed`` with ``failed_files`` and ``isolated_failures``), the journal says what
happened, and the playlist carry and the Plex sync cover only the files actually written.
Synthetic media only; Plex is the in-process fake of the 0.7.46 tests.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from tests.unit.application.test_v0748_write_readiness import adts_frames
from tests.unit.automation.test_v0746_artist_names import (
    SLASH,
    _library,
    _recorded_moves,
    _tags,
    write_mp3,
)

import beatneat.application.metadata_mutation as metadata_mutation
from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.audio.id3_writer import CodecMismatchError, ManagedID3Values
from beatneat.automation.api import create_api_app
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    MoveRecorder,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.repositories import InventoryRepository

pytestmark = pytest.mark.allow_loopback

LOOKALIKE = f"AC{SLASH}DC"
EXTRA_TITLES = ("Shoot to Thrill", "What Do You Do for Money Honey", "Given the Dog a Bone")
POISON = "Have a Drink on Me"
DAMAGED = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


def _acdc(library: Path, title: str) -> Path:
    return library / "AC" / f"{LOOKALIKE} - {title}.mp3"


def _add_acdc(service: AutomationService, library: Path, titles: tuple[str, ...]) -> list[Path]:
    paths = [
        write_mp3(
            _acdc(library, title),
            title=title,
            artist=LOOKALIKE,
            album_artist=LOOKALIKE,
            album="Back in Black",
        )
        for title in titles
    ]
    service.scan(roots=[library])
    invalidate_artist_name_model_cache()
    return paths


def _write_aac_mp3(path: Path, *, title: str, artist: str) -> Path:
    """The Journey shape: an ID3 tag and audio the ID3 writer cannot verify as MPEG."""

    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=["Arrival"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(adts_frames())
    return path


def _store_audit(service: AutomationService, path: Path, findings: list[dict[str, str]]) -> None:
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary="Fail · 1 audit finding(s)",
            findings_document=json.dumps(findings, separators=(",", ":"), sort_keys=True),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 10, 3, tzinfo=UTC),
        )


@contextmanager
def _failing_writes(
    monkeypatch: pytest.MonkeyPatch, titles: set[str], *, on_fail: Any = None
) -> Iterator[list[str]]:
    """The writer refuses the staged copy of every file titled one of ``titles``.

    It passes the read-only preview (the bytes are valid MPEG), then fails the way the Journey
    file failed: ``CodecMismatchError`` from the staging step, inside the bulk transaction.
    """

    original = metadata_mutation.stage_id3_copy
    failed: list[str] = []

    def stage(source: Any, destination: Any, values: ManagedID3Values, **kwargs: Any) -> Path:
        if values.title in titles:
            failed.append(str(values.title))
            if on_fail is not None:
                on_fail(values.title)
            raise CodecMismatchError(
                "The source is not a verified MPEG Layer III stream. AAC or another codec "
                "stored under an .mp3 filename cannot be modified safely."
            )
        return original(source, destination, values, **kwargs)

    monkeypatch.setattr(metadata_mutation, "stage_id3_copy", stage)
    yield failed


def _journal(service: AutomationService) -> list[dict[str, Any]]:
    return list(service.artist_name_journal(kinds=["unify"])["items"])


# -- preview: refused before anything is bound --------------------------------------------------


def test_preview_refuses_a_codec_mismatched_and_a_damaged_file_and_never_binds_them(
    tmp_path: Path,
) -> None:
    service, library, _plex = _library(tmp_path)
    journey = _write_aac_mp3(_acdc(library, "All The Way"), title="All The Way", artist=LOOKALIKE)
    service.scan(roots=[library])
    damaged = _acdc(library, "Hells Bells")
    _store_audit(service, damaged, DAMAGED)
    invalidate_artist_name_model_cache()
    originals = {path: path.read_bytes() for path in (journey, damaged)}
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
        )
    finally:
        service.close()

    refused = {Path(item["path"]).name: item for item in preview["refused"]}
    mismatch = refused[journey.name]
    assert mismatch["reason"] == "not_writable_codec_mismatch"
    assert mismatch["detected"] == "aac_adts" and mismatch["format"] == "mp3"
    assert "not a verified MPEG Layer III stream" in mismatch["message"]
    assert refused[damaged.name]["reason"] == "damaged_source"
    assert refused[damaged.name]["damage_codes"] == ["mpeg_header_missing"]
    assert preview["refused_by_reason"] == {
        "damaged_source": 1,
        "not_writable_codec_mismatch": 1,
    }
    planned = {Path(item["path"]).name for item in preview["files"]}
    assert planned == {f"{LOOKALIKE} - Back in Black.mp3"}
    assert result["status"] == "completed" and result["file_count"] == 1
    assert result["failed_files"] == [] and result["isolated_failures"] == []
    assert {path: path.read_bytes() for path in originals} == originals


def test_a_path_named_unwritable_file_is_refused_with_its_reason(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path)
    journey = _write_aac_mp3(_acdc(library, "Journey"), title="Journey", artist=LOOKALIKE)
    service.scan(roots=[library])
    invalidate_artist_name_model_cache()
    try:
        preview = service.preview_artist_name_unify(paths=[journey])
    finally:
        service.close()

    assert preview["file_count"] == 0 and preview["confirmation_id"] is None
    assert [item["reason"] for item in preview["refused"]] == ["not_writable_codec_mismatch"]


# -- execute: a write-time failure is isolated --------------------------------------------------


def test_a_file_failing_at_write_time_is_isolated_and_the_rest_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, plex = _library(tmp_path, plex_enabled=True)
    extra = _add_acdc(service, library, (*EXTRA_TITLES, POISON))
    poison = _acdc(library, POISON)
    # Plex knows every look-alike file; one playlist holds the poison file and a written one.
    for index, path in enumerate(extra, start=20):
        plex.track(str(index), "902", "/music/AC/" + path.name)
    poison_key = str(20 + len(extra) - 1)
    plex.playlist("143150", "Classic Rock", ["2", poison_key, "4"])
    synced: list[list[str]] = []
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}  # type: ignore[method-assign,assignment,misc]

    def execute_sync(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        synced.append([str(path) for path in paths])
        return {"status": "accepted"}

    service.execute_plex_sync = execute_sync  # type: ignore[method-assign,assignment]
    original = poison.read_bytes()
    moves: list[MoveRecorder] = []
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        with _failing_writes(monkeypatch, {POISON}) as failed, _recorded_moves(service, moves):
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
            )
        journal = _journal(service)
        carries = [
            carry.document()
            for carry in PlexPlaylistCarryStore(service.session_factory).list_recent(limit=50)
        ]
        recorded = ArtistNameAuthorityStore(service.session_factory).canonical_for_key("acdc")
        shoot = _tags(library / "AC" / "AC_DC - Shoot to Thrill.mp3")
        unify_syncs = list(synced)
        undone = service.undo_artist_name_unify(result["operation_id"])
    finally:
        service.close()

    planned = {Path(item["path"]).name for item in preview["files"]}
    assert f"{LOOKALIKE} - {POISON}.mp3" in planned and len(planned) == 6
    assert failed == [POISON]  # tried once, then isolated
    assert result["status"] == "partial"
    assert result["file_count"] == 5 and result["failed_count"] == 1
    (failure,) = result["failed_files"]
    assert failure == {
        "path": str(poison),
        "reason": "not_writable_codec_mismatch",
        "message": failure["message"],
        "round": 0,
        "recovery_required": False,
        # 0.7.60: the failure's own detail (no operating-system error here). 0.8.62: with the
        # error's own words and its plain reason.
        "detail": {
            "error_kind": "CodecMismatchError",
            "step": "write_staged_copy",
            "message": failure["detail"]["message"],
            "reason": failure["detail"]["reason"],
        },
    }
    assert "not a verified MPEG Layer III stream" in failure["message"]
    assert "not a verified MPEG Layer III stream" in failure["detail"]["message"]
    (isolated,) = result["isolated_failures"]
    # Sorted by path, the poison file is third: two files were written, then restored.
    assert (isolated["round"], isolated["isolated"], isolated["files_restored"]) == (0, True, 2)
    assert isolated["files_in_round"] == 6 and isolated["bulk_operation_id"]
    assert result["isolation_rounds"] == 1 and result["not_written"] == []
    assert result["recovery_required"] is False
    # The executed set is the confirmed set without the failing file; nothing new.
    written = {Path(item["source"]).name for item in result["files"]}
    assert written == planned - {poison.name}
    assert poison.read_bytes() == original
    assert shoot["TPE1"] == ["AC/DC"] and shoot["TPE2"] == ["AC/DC"]
    # One playlist carry scope per round; the written round moved only written files.
    assert len(moves) == 2 and moves[0].moves == []
    assert poison not in moves[1].sources
    assert {source.name for source, _target in moves[1].moves} == written
    summary = result["playlist_carry"]
    assert summary["captured_count"] == 1  # the written file's entry, not the poison file's
    open_sources = {
        Path(carry["source_path"]).name for carry in carries if carry["state"] != "ABANDONED"
    }
    assert poison.name not in open_sources
    assert isolated["playlist_carry"]["captured_count"] == 2
    # The Plex sync got exactly the written files.
    assert len(unify_syncs) == 1 and sorted(unify_syncs[0]) == sorted(
        item["target"] for item in result["files"]
    )
    assert str(poison) not in unify_syncs[0]
    # A Plex artist whose tracks still include the unwritten file is not merged.
    merge = next(m for m in result["plex_artist_merges"] if m["identity_id"] == "k:acdc")
    assert merge["outcome"] == "skipped"
    assert merge["refused"][0]["reason"] == "tags_still_differ"
    # The journal: written (with the failure), then completed; the spelling is recorded.
    assert [item["state"] for item in journal] == ["COMPLETED"]
    assert journal[0]["details"]["failed_files"][0]["path"] == str(poison)
    assert journal[0]["details"]["isolation_rounds"] == 1
    assert recorded is not None and recorded.canonical_name == "AC/DC"
    # Undo restores exactly the written files.
    assert undone["restored_count"] == 5
    assert poison.read_bytes() == original


def test_isolation_is_bounded_and_names_every_unwritten_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    titles = ("A1", "A2", "A3", "A4", "A5", "A6")
    _add_acdc(service, library, titles)
    originals = {path: path.read_bytes() for path in (library / "AC").iterdir()}
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        with _failing_writes(monkeypatch, {"A1", "A2", "A3", "A4"}) as failed:
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
            )
        journal = _journal(service)
        recorded = ArtistNameAuthorityStore(service.session_factory).canonical_for_key("acdc")
    finally:
        service.close()

    assert failed == ["A1", "A2", "A3", "A4"]
    assert result["status"] == "failed" and result["file_count"] == 0
    assert [Path(item["path"]).stem for item in result["failed_files"]] == [
        f"{LOOKALIKE} - A{index}" for index in range(1, 5)
    ]
    assert [item["round"] for item in result["failed_files"]] == [0, 1, 2, 3]
    assert [item["isolated"] for item in result["isolated_failures"]] == [True, True, True, False]
    assert result["isolation_rounds"] == 3
    unwritten = {Path(item["path"]).name for item in result["not_written"]}
    assert unwritten == {
        f"{LOOKALIKE} - A5.mp3",
        f"{LOOKALIKE} - A6.mp3",
        f"{LOOKALIKE} - Back in Black.mp3",
        f"{LOOKALIKE} - Hells Bells.mp3",
    }
    assert {item["reason"] for item in result["not_written"]} == {"isolation_limit"}
    assert "Preview again" in result["message"]
    assert result["undo"]["available"] is False and result["authority_recorded"] == 0
    assert {path: path.read_bytes() for path in (library / "AC").iterdir()} == originals
    assert [item["state"] for item in journal] == ["FAILED"]
    assert "no file was left half-written" in journal[0]["message"]
    assert recorded is None


def test_a_file_changed_between_rounds_is_left_out_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    _add_acdc(service, library, ("B1", "B2", "B3"))
    edited = _acdc(library, "B3")

    def edit(_title: object) -> None:
        with edited.open("ab") as stream:
            stream.write(b"edited between rounds")

    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        with _failing_writes(monkeypatch, {"B1"}, on_fail=edit):
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
            )
    finally:
        service.close()

    reasons = {Path(item["path"]).stem: item["reason"] for item in result["failed_files"]}
    assert reasons == {
        f"{LOOKALIKE} - B1": "not_writable_codec_mismatch",
        f"{LOOKALIKE} - B3": "source_changed",
    }
    assert result["status"] == "partial" and result["file_count"] == 3
    assert edited.exists() and edited.read_bytes().endswith(b"edited between rounds")
    assert not (library / "AC" / "AC_DC - B3.mp3").exists()


def test_a_failed_restore_stops_isolation_and_requires_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    _add_acdc(service, library, ("C1", "C2"))

    def broken_undo(self: object, *_args: object, **_kwargs: object) -> Any:
        raise MetadataMutationError("Undo restoration failed exact verification.")

    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        with _failing_writes(monkeypatch, {"C1"}) as failed:
            monkeypatch.setattr(MetadataMutationExecutor, "undo", broken_undo)
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
            )
        journal = _journal(service)
    finally:
        service.close()

    # "Back in Black" (sorted first) was written; restoring it failed, so nothing else runs.
    assert failed == ["C1"]
    assert result["status"] == "failed" and result["recovery_required"] is True
    assert result["isolated_failures"][0]["isolated"] is False
    assert {item["reason"] for item in result["not_written"]} == {"recovery_required"}
    assert "run recovery" in result["message"]
    assert [item["state"] for item in journal] == ["FAILED"]
    assert "requires transaction recovery" in journal[0]["message"]


def test_one_failing_file_alone_is_a_structured_failure_not_an_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    source = library / "Eagles" / "The Eagles - Desperado.mp3"
    original = source.read_bytes()
    try:
        preview = service.preview_artist_name_unify(paths=[source])
        with _failing_writes(monkeypatch, {"Desperado"}):
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], paths=[source]
            )
        journal = _journal(service)
    finally:
        service.close()

    assert result["status"] == "failed" and result["file_count"] == 0
    assert result["failed_files"][0]["path"] == str(source)
    assert result["failed_files"][0]["reason"] == "not_writable_codec_mismatch"
    assert result["isolation_rounds"] == 0 and result["not_written"] == []
    assert result["recovery_required"] is False
    assert source.read_bytes() == original
    assert [item["state"] for item in journal] == ["FAILED"]


# -- every interface returns the structured result; domain errors are never a 500 ---------------


def _partial_scenario(base: Path) -> tuple[AutomationService, Path]:
    service, library, _plex = _library(base)
    _add_acdc(service, library, (POISON, "D2"))
    return service, library


def test_api_mcp_and_cli_return_the_same_structured_partial_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    arguments = {"identity_ids": ["k:acdc"]}
    outcomes: dict[str, dict[str, Any]] = {}
    with _failing_writes(monkeypatch, {POISON}):
        for surface in ("http_generic", "http_route", "mcp"):
            service, _library_root = _partial_scenario(tmp_path / surface)
            try:
                preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
                body = {**arguments, "confirmation_id": preview["confirmation_id"]}
                if surface == "mcp":
                    outcomes[surface] = asyncio.run(_mcp_execute(create_mcp_server(service), body))
                else:
                    headers = {"Authorization": "Bearer test-token"}
                    with TestClient(create_api_app(service, api_token="test-token")) as client:
                        response = (
                            client.post(
                                "/v1/operations/library.artist_names.unify.execute",
                                json={"arguments": body},
                                headers=headers,
                            )
                            if surface == "http_generic"
                            else client.post(
                                "/v1/library/artist-names/unify/execute",
                                json=body,
                                headers=headers,
                            )
                        )
                    assert response.status_code == 200, response.text
                    outcomes[surface] = response.json()
            finally:
                service.close()
        # The CLI opens its own service on a prepared library (Plex off, as stored).
        service, _library_root = _partial_scenario(tmp_path / "cli")
        service.close()
        monkeypatch.setattr(
            AppPaths,
            "from_platform",
            classmethod(lambda cls: AppPaths.from_base(tmp_path / "cli" / "app")),
        )
        invalidate_artist_name_model_cache()
        capsys_preview = _cli(["library.artist_names.unify.preview", json.dumps(arguments)])
        body = {**arguments, "confirmation_id": capsys_preview["confirmation_id"]}
        outcomes["cli"] = _cli(["library.artist_names.unify.execute", json.dumps(body)])

    for surface, outcome in outcomes.items():
        assert outcome["status"] == "partial", surface
        assert outcome["file_count"] == 3, surface
        assert [Path(item["path"]).name for item in outcome["failed_files"]] == [
            f"{LOOKALIKE} - {POISON}.mp3"
        ], surface
        assert outcome["isolation_rounds"] == 1, surface
        assert outcome["failed_files"][0]["reason"] == "not_writable_codec_mismatch", surface


async def _mcp_execute(server: Any, body: dict[str, Any]) -> dict[str, Any]:
    async with Client(server) as client:
        reply = await client.call_tool("library_artist_names_unify_execute", body)
        assert reply.is_error is False
        return dict(reply.structured_content or {})


def _cli(arguments: list[str]) -> dict[str, Any]:
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(["automation", "call", arguments[0], "--input", arguments[1]])
    assert code == 0
    return dict(json.loads(buffer.getvalue()))


def _mock_service(error: Exception) -> Mock:
    service = Mock(spec=AutomationService)
    service.invoke.side_effect = error
    service.execute_artist_name_unify.side_effect = error
    service.preview_artist_name_unify.side_effect = error
    service.undo_artist_name_unify.side_effect = error
    return service


@pytest.mark.parametrize(
    ("error", "status", "kind", "recovery"),
    [
        (
            BulkMetadataMutationError(
                "Bulk Apply failed and every completed file was restored from its verified backup.",
                compensated=True,
            ),
            409,
            "bulk_metadata_mutation_failed",
            False,
        ),
        (
            BulkMetadataMutationError(
                "Bulk Apply stopped and requires recovery; completed member evidence was "
                "preserved.",
                compensated=False,
            ),
            409,
            "bulk_metadata_mutation_failed",
            True,
        ),
        (
            MetadataMutationError("The source changed after authorization; Apply was refused."),
            409,
            "metadata_mutation_failed",
            None,
        ),
    ],
)
def test_domain_errors_are_structured_4xx_never_500(
    error: Exception, status: int, kind: str, recovery: bool | None
) -> None:
    cause = CodecMismatchError("The source is not a verified MPEG Layer III stream.")
    error.__cause__ = MetadataMutationError(f"Managed ID3 staging failed safely: {cause}")
    service = _mock_service(error)
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        responses = [
            client.post(
                "/v1/operations/library.artist_names.unify.execute",
                json={"arguments": {"confirmation_id": "c"}},
                headers=headers,
            ),
            client.post(
                "/v1/operations/review.apply.execute",
                json={"arguments": {}},
                headers=headers,
            ),
            client.post(
                "/v1/library/artist-names/unify/execute",
                json={"identity_ids": ["k:acdc"], "confirmation_id": "c"},
                headers=headers,
            ),
        ]
    for response in responses:
        assert response.status_code == status, response.text
        detail = response.json()["detail"]
        assert detail["error"] == kind
        assert detail["message"] == str(error)
        if recovery is not None:
            assert detail["recovery_required"] is recovery
            assert detail["files_restored"] is (not recovery)
        assert "not a verified MPEG Layer III stream" in detail["cause"]


def test_refusals_on_the_artist_name_routes_are_400_not_500() -> None:
    service = _mock_service(ValueError("The files changed since the preview; nothing was written."))
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        routes = (
            ("/v1/library/artist-names/unify/preview", {"identity_ids": ["k:acdc"]}),
            (
                "/v1/library/artist-names/unify/execute",
                {"identity_ids": ["k:acdc"], "confirmation_id": "c"},
            ),
            ("/v1/library/artist-names/unify/undo", {"operation_id": "a" * 32}),
        )
        responses = [client.post(route, json=body, headers=headers) for route, body in routes]
        generic = client.post(
            "/v1/operations/library.artist_names.unify.execute",
            json={"arguments": {}},
            headers=headers,
        )
    assert [response.status_code for response in responses] == [400, 400, 400]
    assert generic.status_code == 400
    assert "changed since the preview" in responses[1].json()["detail"]


def test_an_unexpected_error_is_still_a_server_error() -> None:
    service = _mock_service(KeyError("bug"))
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(
        create_api_app(service, api_token="test-token"), raise_server_exceptions=False
    ) as client:
        response = client.post(
            "/v1/operations/library.artist_names.unify.execute",
            json={"arguments": {}},
            headers=headers,
        )
    assert response.status_code == 500


def test_the_capability_catalog_names_readiness_and_isolation(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    execute = catalog["library.artist_names.unify.execute"]
    assert execute["mutates_media"] is True and execute["confirmation"] == "preview_id"
    assert "failed_files" in execute["summary"]
    assert "write readiness" in catalog["library.artist_names.unify.preview"]["summary"]
