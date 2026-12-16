"""0.7.50: writes manage the MusicBrainz release identity; written files are audited and repaired.

The defect: no tag writer wrote or cleared the MusicBrainz
identifiers, so a track the Various Artists cleanup moved from a compilation to the artist's
original album kept the compilation's release, release group, release track and album-artist ids,
which Plex, Picard and the duplicate-album rules trust.

Synthetic UAT fixtures and the real transaction services only. Each fixture file is tagged the
way Picard tags a compilation track; ``_pre_0750`` replays the old write (no MusicBrainz plan)
so the audit and the repair can be exercised on files written before this version.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TIPL, TPE2, TXXX, UFID
from sqlalchemy import select
from tests.unit.automation.test_v0744_plex_album_duplicates import FakeAlbumPlex, Mapper

import beatneat.application.metadata_mutation as metadata_mutation
import beatneat.automation.release_id_operations as release_id_operations
import beatneat.automation.service as automation_module
from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.plex_integration import PlexClient
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.write_readiness import WriteRefusal
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import ProviderResultModel, ReviewDecisionModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import RELEASE_IDS_PROVIDER
from beatneat.domain.release_identity import (
    VARIOUS_ARTISTS_ID,
    MusicBrainzIdentifiers,
    ReleaseIdentityPlan,
)

COMPILATION = "e440f006-1111-4222-8333-444444444444"
COMPILATION_GROUP = "8e0f3618-1111-4222-8333-444444444444"
COMPILATION_RECORDING = "c15427e8-be33-4ee9-becf-9c4fe8ec46b6"
OTHER_COMPILATION = "f440f006-1111-4222-8333-444444444444"
OTHER_RECORDING = "d15427e8-be33-4ee9-becf-9c4fe8ec46b6"
ARTIST = "c3cceeed-3332-4cf0-8c4c-bbde425147b6"
ACOUSTID = "3487396a-56a2-4c04-858c-d7d0bacae0ce"
RELEASE = uat_seed._RELEASE_ID
GROUP = uat_seed._RELEASE_GROUP_ID
RECORDING = uat_seed._RECORDING_ID
NOTE = "Discogs r123456: the original album of this recording."
CREDITS = [["producer", "Keith Forsey"], ["engineer", "Steve Hall"]]


def picard(
    path: Path,
    *,
    album_id: str = COMPILATION,
    release_group: str = COMPILATION_GROUP,
    recording: str = COMPILATION_RECORDING,
    album_artist: str = "Various Artists",
    album_artist_id: str | None = VARIOUS_ARTISTS_ID,
    companions: bool = True,
) -> None:
    """Tag ``path`` the way Picard tags a track of a release (TXXX frames and UFID)."""

    tags = ID3(path)
    tags.delall("TPE2")
    tags.add(cast(Any, TPE2)(encoding=3, text=[album_artist]))
    values = {
        "MusicBrainz Album Id": album_id,
        "MusicBrainz Release Group Id": release_group,
        "MusicBrainz Artist Id": ARTIST,
        "Acoustid Id": ACOUSTID,
    }
    if album_artist_id is not None:
        values["MusicBrainz Album Artist Id"] = album_artist_id
    if companions:
        values |= {
            "MusicBrainz Release Track Id": "537a8d88-7feb-304a-b7ee-c72110d8bcd3",
            "MusicBrainz Album Type": "album/compilation",
            "MusicBrainz Album Status": "official",
            "MusicBrainz Album Release Country": "US",
            "BARCODE": "602527514215",
            "CATALOGNUMBER": "B0014885-02",
            "ASIN": "B0043JJ5EG",
        }
    for description, value in values.items():
        tags.add(cast(Any, TXXX)(encoding=3, desc=description, text=[value]))
    tags.add(cast(Any, UFID)(owner="http://musicbrainz.org", data=recording.encode()))
    tags.delall("TIPL")
    tags.add(cast(Any, TIPL)(encoding=3, people=CREDITS))
    tags.save(path, v2_version=3)


@pytest.fixture(autouse=True)
def _picard_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        picard(path)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    invalidate_artist_name_model_cache()
    invalidate_album_catalog_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0,))


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    return seeded, AutomationService.open(seeded.app_paths)


def _copy(
    service: AutomationService, seeded: UatSeedResult, name: str, **tags: Any
) -> tuple[Path, str]:
    """A researched copy of the seeded source (retagged with ``tags`` before its scan)."""

    copy = seeded.media_directory / name / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    if tags:
        source = ID3(copy)
        for key in [key for key in source if key.startswith(("TXXX:Music", "UFID"))]:
            del source[key]
        source.save(copy, v2_version=3)
        picard(copy, **tags)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(copy)
    candidates = service.list_candidates(copy)["items"]
    return copy, str(candidates[0]["id"])


def _apply(
    service: AutomationService, path: Path, candidate_id: str, **locks: bool
) -> dict[str, Any]:
    preview = service.preview_review_apply(path, candidate_id, **locks)
    result = service.execute_review_apply(
        path,
        candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        **locks,
    )
    return {"preview": preview, "result": result}


@contextmanager
def _pre_0750(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Writes as before 0.7.50: no MusicBrainz identifier is managed."""

    def unmanaged(*_args: Any, **_kwargs: Any) -> ReleaseIdentityPlan:
        return ReleaseIdentityPlan(
            rule="not_managed", tags=None, reason="pre-0.7.50", current=MusicBrainzIdentifiers()
        )

    with monkeypatch.context() as patch:
        patch.setattr(automation_module, "plan_write_release_identity", unmanaged)
        yield


def _ids(path: Path) -> MusicBrainzIdentifiers:
    identifiers = read_musicbrainz_identifiers(path)
    assert identifiers is not None
    return identifiers


def _compilation_payload(service: AutomationService, run_id: str) -> None:
    """Research evidence that names the compilation release (a recording's release list)."""

    with service.session_factory.begin() as session:
        session.add(
            ProviderResultModel(
                id=str(uuid.uuid4()),
                identification_run_id=run_id,
                provider_lookup_job_id=None,
                provider="musicbrainz",
                result_kind="recording",
                external_id=COMPILATION_RECORDING,
                payload=json.dumps(
                    {
                        "recording_id": COMPILATION_RECORDING,
                        "artist_identities": [],
                        "releases": [
                            {
                                "release_id": COMPILATION,
                                "title": "Synthetic Compilation",
                                "release_group_id": COMPILATION_GROUP,
                                "release_group_title": "Synthetic Compilation",
                            }
                        ],
                    }
                ),
                from_cache=False,
                retrieved_at=datetime.now(UTC),
            )
        )


# -- writes manage the release identity --------------------------------------------------------


def test_an_approved_musicbrainz_release_is_written_and_undo_restores_the_old_ids(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(tmp_path, "release-context")
    try:
        original = seeded.source_path.read_bytes()
        service.approve(seeded.source_path, seeded.candidate_id)
        applied = _apply(service, seeded.source_path, seeded.candidate_id)
        written = _ids(seeded.source_path)
        undone = service.undo_review_apply(applied["result"]["operation_id"])
    finally:
        service.close()

    plan = applied["preview"]["release_identity"]
    assert plan["rule"] == "release_context"
    assert plan["release_context"]["release_id"] == RELEASE
    changed = {change["field"]: change["action"] for change in plan["changes"]}
    assert changed["album_id"] == "set" and changed["barcode"] == "remove"
    assert changed["album_artist_ids"] == "remove"  # Various Artists of the compilation
    managed = applied["preview"]["manifest"]["managed_values"]["musicbrainz"]
    assert managed["album_id"] == [RELEASE] and managed["asin"] == []
    assert applied["result"]["release_identity"]["rule"] == "release_context"
    assert written == MusicBrainzIdentifiers(
        album_id=(RELEASE,),
        release_group_id=(GROUP,),
        artist_ids=(ARTIST,),
        recording_id=(RECORDING,),
        album_type=("album",),
        album_status=("official",),
        release_country=("US",),
    )
    assert undone["operation_id"]
    assert seeded.source_path.read_bytes() == original


def test_reviewer_values_without_a_release_remove_the_former_release(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "values-without-release")
    try:
        approved = service.approve_values(
            seeded.source_path, album="Universal Mother", evidence_note=NOTE
        )
        applied = _apply(service, seeded.source_path, approved["candidate_id"])
        written = _ids(seeded.source_path)
    finally:
        service.close()

    assert applied["preview"]["release_identity"]["rule"] == "album_changed"
    # The recording, the artist and AcoustID stay; the compilation's release goes.
    assert written == MusicBrainzIdentifiers(
        artist_ids=(ARTIST,), recording_id=(COMPILATION_RECORDING,)
    )
    assert ID3(seeded.source_path).getall("TXXX:Acoustid Id")[0].text == [ACOUSTID]


def test_reviewer_values_with_a_release_candidate_write_that_release(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "values-with-release")
    try:
        approved = service.approve_values(
            seeded.source_path,
            album="Synthetic Verified Album (Remastered)",
            evidence_note=NOTE,
            release_candidate_id=seeded.candidate_id,
        )
        _apply(service, seeded.source_path, approved["candidate_id"])
        written = _ids(seeded.source_path)
    finally:
        service.close()

    assert written.album_id == (RELEASE,) and written.release_group_id == (GROUP,)
    assert written.barcode == () and written.album_artist_ids == ()


def test_an_identity_only_write_keeps_the_release_identifiers(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "identity-only")
    try:
        before = _ids(seeded.source_path)
        service.approve(seeded.source_path, seeded.candidate_id, lock_album=True)
        applied = _apply(service, seeded.source_path, seeded.candidate_id, lock_album=True)
        written = _ids(seeded.source_path)
    finally:
        service.close()

    assert applied["preview"]["release_identity"]["rule"] == "album_unchanged"
    assert written.album_id == before.album_id == (COMPILATION,)
    for field in ("release_group_id", "release_track_id", "album_type", "barcode", "asin"):
        assert written.value(field) == before.value(field), field
    # The approved candidate names another recording: the recording id follows it.
    assert written.recording_id == (RECORDING,)


def test_an_artist_name_unification_never_touches_the_identifiers(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "unify-keeps-ids")
    try:
        before = _ids(seeded.source_path)
        service.set_artist_name_override("MP3 CLEANER UAT")
        preview = service.preview_artist_name_unify(identity_ids=["k:mp3cleaneruat"])
        service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:mp3cleaneruat"]
        )
        after = _ids(seeded.source_path)
    finally:
        service.close()

    assert after == before


def test_full_auto_writes_the_release_it_researched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "full-auto")
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        row = service._review_queue_item(seeded.source_path)
        assert row is not None
        eligible = replace(row, reason="Supported canonical fixture release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (eligible, False))
        monkeypatch.setattr(
            automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
        )
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=preview["confirmation_id"]
        )
        item = result["items"][0]
        written = _ids(Path(item["target_path"]))
    finally:
        service.close()

    assert item["outcome"] == "applied"
    assert written.album_id == (RELEASE,) and written.release_group_id == (GROUP,)
    assert written.barcode == () and written.release_track_id == ()


def test_bulk_apply_writes_each_members_release_identity(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "bulk-apply")
    try:
        copy, copy_candidate = _copy(service, seeded, "bulk")
        service.approve(seeded.source_path, seeded.candidate_id)
        approved = service.approve_values(copy, album="Other Album", evidence_note=NOTE)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(copy), "candidate_id": approved["candidate_id"]},
        ]
        preview = service.preview_bulk_review_apply(selections)
        service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        researched, supplied = _ids(seeded.source_path), _ids(copy)
    finally:
        service.close()
    del copy_candidate

    changes = {
        Path(item["source"]): item["managed"] for item in preview["release_identity_changes"]
    }
    assert changes[seeded.source_path]["album_id"] == [RELEASE]
    assert changes[copy]["album_id"] == []
    assert researched.album_id == (RELEASE,)
    assert supplied.album_id == () and supplied.recording_id == (COMPILATION_RECORDING,)


# -- the audit and the repair of files written before 0.7.50 ------------------------------------


def _written_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "repair"
) -> tuple[AutomationService, UatSeedResult, dict[str, Path]]:
    """Four files written the pre-0.7.50 way.

    ``set`` (the seeded file): research chose the MusicBrainz release; the file keeps the
    compilation. ``remove``: reviewer values, another album; research names the compilation.
    ``unverified``: reviewer values; nothing names the file's release. ``ok``: research chose
    the release the file already carries.
    """

    seeded, service = _seed(tmp_path, name)
    remove, _remove_candidate = _copy(service, seeded, "remove")
    unverified, _unverified_candidate = _copy(
        service, seeded, "unverified", album_id=OTHER_COMPILATION, recording=OTHER_RECORDING
    )
    ok, ok_candidate = _copy(
        service,
        seeded,
        "ok",
        album_id=RELEASE,
        release_group=GROUP,
        recording=RECORDING,
        album_artist="MP3 Cleaner UAT",
        album_artist_id=None,
        companions=False,
    )
    _compilation_payload(service, seeded.identification_run_id)
    with _pre_0750(monkeypatch):
        service.approve(seeded.source_path, seeded.candidate_id)
        _apply(service, seeded.source_path, seeded.candidate_id)
        for path, album in ((remove, "Other Album"), (unverified, "Third Album")):
            approved = service.approve_values(path, album=album, evidence_note=NOTE)
            _apply(service, path, approved["candidate_id"])
        service.approve(ok, ok_candidate)
        _apply(service, ok, ok_candidate)
    files = {"set": seeded.source_path, "remove": remove, "unverified": unverified, "ok": ok}
    return service, seeded, files


def test_the_audit_classifies_every_written_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "audit")
    try:
        audit = service.audit_release_ids(
            statuses=["ok", "set_release", "remove_stale", "unverified"]
        )
        problems = service.audit_release_ids()
    finally:
        service.close()

    by_path = {Path(item["path"]): item for item in audit["items"]}
    assert {by_path[path]["status"] for path in files.values()} == {
        "set_release",
        "remove_stale",
        "unverified",
        "ok",
    }
    assert by_path[files["set"]]["status"] == "set_release"
    assert by_path[files["set"]]["release_group_conflict"] is True
    assert by_path[files["set"]]["release_context"]["release_id"] == RELEASE
    assert by_path[files["remove"]]["status"] == "remove_stale"
    assert by_path[files["remove"]]["evidence"]["release_title"] == "Synthetic Compilation"
    assert by_path[files["unverified"]]["status"] == "unverified"
    assert by_path[files["ok"]]["status"] == "ok"
    assert audit["summary"]["case_a_set_release"] == 1
    assert audit["summary"]["case_a_release_group_conflict"] == 1
    assert audit["summary"]["case_b_remove_stale"] == 1
    assert audit["summary"]["case_b_unverified"] == 1
    # Case c: one release on written files of different albums.
    (group,) = audit["conflict_groups"]
    assert group["album_id"] == COMPILATION
    assert {Path(item["path"]) for item in group["files"]} == {files["set"], files["remove"]}
    assert audit["read_only"] is True
    assert audit["next_action"] == "library.release_ids.repair.preview"
    assert {item["status"] for item in problems["items"]} == {
        "set_release",
        "remove_stale",
        "unverified",
    }


def test_unread_move_leaves_the_whole_release_repair_ready_to_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch)
    try:
        paths = [files["set"], files["remove"]]
        before = [path.read_bytes() for path in paths]
        preview = service.preview_release_id_repair(paths=paths)
        assert preview["file_count"] == 2
        with monkeypatch.context() as patch:
            patch.setattr(service, "unread_navidrome_moves", lambda _: frozenset({files["remove"]}))
            with pytest.raises(ValueError, match="Navidrome hasn't read the move yet"):
                service.execute_release_id_repair(
                    confirmation_id=preview["confirmation_id"], paths=paths
                )
        assert [path.read_bytes() for path in paths] == before
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=paths
        )
        assert result["status"] == "completed" and result["file_count"] == 2
        assert _ids(files["set"]).album_id == (RELEASE,)
        assert _ids(files["remove"]).album_id == ()
    finally:
        service.close()


def test_the_repair_writes_the_planned_ids_and_undo_restores_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "repair-flow")
    try:
        # A two-role involved-people frame (the old write kept only its producer).
        credits = ID3(files["remove"])
        credits.delall("TIPL")
        credits.add(cast(Any, TIPL)(encoding=3, people=CREDITS))
        credits.save(files["remove"], v2_version=3)
        originals = {name: path.read_bytes() for name, path in files.items()}
        tipl_before = [frame.people for frame in ID3(files["remove"]).getall("TIPL")]
        paths = [files["set"], files["remove"], files["unverified"], files["ok"]]
        preview = service.preview_release_id_repair(paths=paths)
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=paths
        )
        repaired = {name: _ids(path) for name, path in files.items()}
        tipl = [frame.people for frame in ID3(files["remove"]).getall("TIPL")]
        after = service.audit_release_ids(statuses=["ok", "set_release", "remove_stale"])
        with service.session_factory() as session:
            providers = set(
                session.scalars(
                    select(ReviewDecisionModel.provider).where(
                        ReviewDecisionModel.candidate_id.like("release-ids:%")
                    )
                )
            )
            latest = IdentificationReviewRepository(session).get_latest_decision(files["set"])
        undone = service.undo_release_id_repair(result["undo"]["operation_id"])
    finally:
        service.close()

    assert preview["file_count"] == 2 and preview["path_changes"] == []
    assert {Path(item["path"]) for item in preview["files"]} == {files["set"], files["remove"]}
    refused = {Path(item["path"]): item["reason"] for item in preview["refused"]}
    assert refused == {files["unverified"]: "unverified"}
    assert {Path(item["path"]) for item in preview["skipped"]} == {files["ok"]}
    assert result["status"] == "completed" and result["file_count"] == 2
    assert result["undo"]["kind"] == "bulk" and result["undo"]["available"] is True
    assert result["plex_album_groups"]["status"] == "skipped"
    assert repaired["set"].album_id == (RELEASE,)
    assert repaired["set"].release_group_id == (GROUP,)
    assert repaired["set"].barcode == () and repaired["set"].album_artist_ids == ()
    assert repaired["remove"] == MusicBrainzIdentifiers(
        artist_ids=(ARTIST,), recording_id=(COMPILATION_RECORDING,)
    )
    assert repaired["unverified"].album_id == (OTHER_COMPILATION,)
    after_status = {Path(item["path"]): item["status"] for item in after["items"]}
    assert after_status[files["set"]] == "ok" and after_status[files["remove"]] == "ok"
    # The repair's decisions are transaction-only: the file's latest Review decision is its own.
    assert providers == {RELEASE_IDS_PROVIDER}
    assert latest is not None and latest.provider != RELEASE_IDS_PROVIDER
    # Only the identifiers changed: the involved-people frame keeps both roles (not managed).
    assert tipl == tipl_before == [CREDITS]
    assert undone["kind"] == "bulk" and undone["restored_count"] == 2
    assert files["set"].read_bytes() == originals["set"]
    assert files["remove"].read_bytes() == originals["remove"]


def test_a_write_that_kept_the_album_left_its_release_ids_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "kept-album")
    try:
        with _pre_0750(monkeypatch):
            service.approve(seeded.source_path, seeded.candidate_id, lock_album=True)
            _apply(service, seeded.source_path, seeded.candidate_id, lock_album=True)
        audit = service.audit_release_ids(statuses=["ok"], paths=[seeded.source_path])
        folder = service.audit_release_ids(statuses=["ok"], folder=seeded.media_directory)
    finally:
        service.close()

    (item,) = audit["items"]
    assert item["status"] == "ok" and "kept the file's album" in item["reason"]
    assert item["planned"] is None and audit["summary_scope"] == "paths"
    assert [entry["path"] for entry in folder["items"]] == [str(seeded.source_path)]


def test_unverified_files_are_repaired_only_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "unverified")
    try:
        preview = service.preview_release_id_repair(
            paths=[files["unverified"]], include_unverified=True
        )
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"],
            paths=[files["unverified"]],
            include_unverified=True,
        )
        repaired = _ids(files["unverified"])
    finally:
        service.close()

    assert preview["by_status"] == {"unverified": 1}
    assert result["undo"]["kind"] == "single"
    assert repaired.album_id == () and repaired.recording_id == (OTHER_RECORDING,)


def test_the_repair_refuses_changes_unwritten_files_and_writer_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, files = _written_library(tmp_path, monkeypatch, "refusals")
    stranger = seeded.media_directory / "never-written.mp3"
    shutil.copyfile(seeded.source_path, stranger)
    try:
        service.scan(selected_files=[stranger])
        preview = service.preview_release_id_repair(paths=[files["set"], stranger])
        assert {Path(item["path"]): item["reason"] for item in preview["refused"]} == {
            stranger: "not_written_by_the_tool"
        }
        # A file that changes after the preview refuses the whole batch.
        tags = ID3(files["set"])
        tags.add(cast(Any, TXXX)(encoding=3, desc="EDITED", text=["after the preview"]))
        tags.save(files["set"], v2_version=3)
        with pytest.raises(ValueError, match="changed since the preview"):
            service.execute_release_id_repair(
                confirmation_id=preview["confirmation_id"], paths=[files["set"], stranger]
            )
        monkeypatch.setattr(
            release_id_operations,
            "write_refusal",
            lambda path, **_kwargs: (
                WriteRefusal(
                    "not_writable_codec_mismatch", "The bytes are AAC.", detected="aac_adts"
                )
                if Path(path) == files["remove"]
                else None
            ),
        )
        refused = service.preview_release_id_repair(paths=[files["remove"]])
    finally:
        service.close()

    assert refused["confirmation_id"] is None
    assert refused["refused"][0]["reason"] == "not_writable_codec_mismatch"
    assert refused["refused_by_reason"] == {"not_writable_codec_mismatch": 1}


def test_a_file_failing_at_write_time_is_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "isolation")
    original_stage = metadata_mutation.stage_id3_copy
    poison = files["remove"]
    original = poison.read_bytes()

    def stage(source: Path, destination: Path, values: Any, **kwargs: Any) -> Path:
        if values.album == "Other Album":
            raise ID3WriteError("The source is not a verified MPEG Layer III stream.")
        return original_stage(source, destination, values, **kwargs)

    try:
        paths = [files["set"], poison]
        preview = service.preview_release_id_repair(paths=paths)
        monkeypatch.setattr(metadata_mutation, "stage_id3_copy", stage)
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=paths
        )
        repaired = _ids(files["set"])
    finally:
        service.close()

    assert result["status"] == "partial" and result["file_count"] == 1
    (failure,) = result["failed_files"]
    assert Path(failure["path"]) == poison and failure["reason"] == "not_writable_staging"
    assert result["isolation_rounds"] == 1
    assert repaired.album_id == (RELEASE,)
    assert poison.read_bytes() == original


def test_undo_names_a_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, seeded, _files = _written_library(tmp_path, monkeypatch, "undo-guard")
    try:
        with service.session_factory() as session:
            from beatneat.db.models import FileTransactionEventModel

            other = session.scalar(
                select(FileTransactionEventModel.operation_id).where(
                    FileTransactionEventModel.event_type == "COMMITTED"
                )
            )
        with pytest.raises(ValueError, match="not a release identity repair"):
            service.undo_release_id_repair(str(other))
        with pytest.raises(ValueError):
            service.undo_release_id_repair("not-an-operation")
    finally:
        service.close()
    del seeded


# -- after the repair the duplicate-album rules merge what one release split ------------------


class _TrackPlex(FakeAlbumPlex):
    """The 0.7.44 fake, answering track lookups by exact file path (``type=10``)."""

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if parsed.path == "/library/sections/1/all" and query.get("type") == ["10"]:
            wanted = query.get("file", [None])[0]
            keys = [key for key, track in self.tracks.items() if track["file"] == wanted]
            self.requests.append((method, parsed.path, dict(headers)))
            return self._container([self._track_item(key) for key in keys])
        return super().__call__(method, url, headers, _t, _m)


def test_after_the_repair_the_split_album_becomes_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, files = _written_library(tmp_path, monkeypatch, "plex-merge")
    library = seeded.media_directory
    plex = _TrackPlex()
    # One album in two containers: the compilation's release group on one file kept them apart.
    plex.album("501", "900", "MP3 Cleaner UAT", "Synthetic Verified Album")
    plex.album("502", "900", "MP3 Cleaner UAT", "Synthetic Verified Album")
    for key, album, path in (("1", "501", files["set"]), ("2", "502", files["ok"])):
        relative = PurePosixPath(*path.relative_to(library).parts).as_posix()
        plex.track(key, album, "/music/" + relative)
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    try:
        before = service.audit_plex_album_duplicates(details=True)
        preview = service.preview_release_id_repair(paths=[files["set"]])
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=[files["set"]]
        )
        group_ids = result["plex_album_groups"]["mergeable_group_ids"]
        merge_preview = service.preview_plex_album_consolidation(group_ids)
        merged = service.execute_plex_album_consolidation(
            group_ids, confirmation_id=merge_preview["confirmation_id"]
        )
    finally:
        service.close()

    (group,) = before["items"]
    assert group["status"] == "keep_separate"
    assert "release_group_conflict" in group["keep_separate_reasons"]
    check = result["plex_album_groups"]
    assert check["status"] == "checked"
    assert [item["status"] for item in check["groups"]] == ["consolidate"]
    assert group_ids == [group["group_id"]]
    assert check["next_action"] == "plex.album_duplicates.consolidate.preview"
    assert merged["verified_count"] == 1
    assert plex.merges == [("501", ["502"])] or plex.merges == [("502", ["501"])]
