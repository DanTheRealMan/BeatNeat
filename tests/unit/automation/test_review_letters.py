"""A single explicit Review preview from independent facts in a synthetic library."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from beatneat.application.letter_repair import plan_letter_repair
from beatneat.audio.synthetic_media import id3_tag_bytes, mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderResultModel,
)
from beatneat.db.repositories import InventoryRepository

NAMES = {"title": "Café", "artist": "青空", "album": "Синий сад", "album_artist": "Στο φως"}
GARBLE = {
    key: name.encode().decode(encoding)
    for (key, name), encoding in zip(
        NAMES.items(), ("latin1", "cp932", "cp1251", "cp1253"), strict=True
    )
}


def _research(service, path, change):
    now = datetime.now(UTC)
    recording, release, run_id, candidate_id = (str(uuid4()) for _ in range(4))
    with service.session_factory.begin() as session:
        record = InventoryRepository(session).get_by_path(path)
        song = session.get(InventoryRecordModel, record.id)
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=3000,
            fingerprint_payload="synthetic",
            fingerprint_digest=uuid4().hex,
            generated_at=now,
        )
        session.add(fingerprint)
        session.flush()
        run = IdentificationRunModel(
            id=run_id,
            inventory_record_id=song.id,
            fingerprint_id=fingerprint.id,
            source_size_bytes=song.size_bytes,
            source_modified_time_ns=song.modified_time_ns,
            resolver_version="40",
            scoring_policy_version="test",
            status="completed",
            final_disposition="review",
            created_at=now,
            completed_at=now,
        )
        song.review_state = "required"
        song.identification_state = "identified"
        song.confidence_score = 0.8
        song.current_fingerprint_id = fingerprint.id
        song.current_identification_run_id = run_id
        song.candidate_count = 1
        proof = ProviderResultModel(
            id=str(uuid4()),
            identification_run_id=run_id,
            provider="musicbrainz",
            result_kind="recording",
            external_id=recording,
            payload=json.dumps(
                {
                    "recording_id": recording,
                    "title": NAMES["title"],
                    "artist_credit": NAMES["artist"],
                    "releases": [
                        {
                            "release_id": release,
                            "title": NAMES["album"],
                            "artist_credit": NAMES["album_artist"],
                        }
                    ],
                }
            ),
            from_cache=False,
            retrieved_at=now,
        )
        candidate = IdentificationCandidateModel(
            id=candidate_id,
            inventory_record_id=song.id,
            identification_run_id=run_id,
            provider="musicbrainz-deep-research",
            provider_recording_id=recording,
            provider_release_id=release,
            **NAMES,
            confidence_score=0.8,
            release_confidence_score=0.85,
            rank=1,
            status="proposed",
            query_summary="Synthetic research.",
            retrieved_at=now,
        )
        data = json.loads(proof.payload)
        match change:
            case "missing":
                pass
            case "recording":
                proof.payload = json.dumps(
                    json.loads(proof.payload) | {"recording_id": str(uuid4())}
                )
            case "echo":
                proof.provider = "manual-values"
            case "manual":
                candidate.provider = "manual-values"
            case "old":
                run.source_size_bytes += 1
            case "fingerprint":
                song.current_fingerprint_id = None
            case "stale":
                song.current_identification_run_id = None
            case "approved":
                song.review_state = "approved"
            case "pending":
                run.status = "running"
            case "selected":
                candidate.status = "selected"
            case "foreign":
                candidate.provider_recording_id = str(uuid4())
            case "finished":
                candidate.status = "applied"
            case "malformed":
                proof.payload = "{"
            case "release":
                candidate.provider_release_id = str(uuid4())
            case "ambiguous":
                data["releases"] *= 2
            case "other_proposal":
                candidate.album = "Other spelling"
                candidate.album_artist = None
            case "other_dossier":
                data["releases"] = []
        if change in {"other_dossier", "ambiguous"}:
            proof.payload = json.dumps(data)
        session.add(run)
        session.flush()
        if change != "missing":
            session.add(proof)
        session.add(candidate)
        return {"inventory_id": song.id, "path": str(path), "candidate_id": candidate_id}


@pytest.fixture
def researched(tmp_path, request):
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        path = tmp_path / "Music" / "Evening.mp3"
        path.parent.mkdir()
        path.write_bytes(id3_tag_bytes({**GARBLE, "My field": "Keep"}) + mpeg_frames(layer=3))
        service.add_root(path.parent)
        service.scan(roots=[path.parent])
        service.update_settings({"backup_directory": str(tmp_path / "recovery")})
        yield service, path, _research(service, path, getattr(request, "param", ""))
    finally:
        service.close()


def _plan(researched, keep=()):
    service, path, args = researched
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        return plan_letter_repair(
            session, record, args["candidate_id"], service._settings(), keep=keep
        )


def test_four_independent_fields_and_review_and_policy_locks(researched):
    service, _path, _args = researched
    plan = _plan(researched)
    assert {item.field: item.after[0] for item in plan.changes} == NAMES
    assert {item.field: item.before[0] for item in plan.changes} == GARBLE
    service.update_settings(
        {"field_policy_title": "never_change", "field_policy_artist": "strong_evidence_only"}
    )
    assert [item.field for item in _plan(researched, ("album_artist",)).changes] == ["album"]


@pytest.mark.parametrize(
    "researched",
    [
        "missing",
        "recording",
        "echo",
        "manual",
        "old",
        "fingerprint",
        "stale",
        "approved",
        "pending",
        "selected",
        "foreign",
        "finished",
        "malformed",
    ],
    indirect=True,
)
def test_never_use_another_song_run_approval_or_unverified_values(researched):
    with pytest.raises(ValueError, match="research"):
        _plan(researched)


@pytest.mark.parametrize(
    "researched", ["release", "ambiguous", "other_proposal", "other_dossier"], indirect=True
)
def test_recording_credit_is_not_proof_of_either_release_field(researched):
    assert [item.field for item in _plan(researched).changes] == ["title", "artist"]


PREVIEW = "review.letters.preview"
EXECUTE = "review.letters.execute"


@pytest.mark.parametrize("marks", ["plain", "research_marks"])
def test_the_identified_release_proves_album_artist_and_respects_typography(tmp_path, marks):
    from beatneat.application.identification_service import IdentificationService
    from beatneat.application.letter_filter import letter_bits
    from beatneat.db.identification_repository import IdentificationWorkRepository
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
    from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

    now = datetime.now(UTC)
    recording_id, release_id = str(uuid4()), str(uuid4())
    title, album, credit = "Café d\u2019été", "L\u2019été", "L\u2019oiseau"
    release = MusicBrainzRelease(
        release_id,
        album,
        "2005",
        "GB",
        "Official",
        str(uuid4()),
        album,
        "2005",
        (),
        "Album",
        credit,
    )

    class Catalog:
        def lookup(self, **kwargs):
            return AcoustIdLookup((AcoustIdMatch(str(uuid4()), 0.98, (recording_id,)),), now, False)

        def recording(self, recording_id, **kwargs):
            return MusicBrainzRecording(recording_id, title, credit, 3000, (release,), now, False)

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        path = tmp_path / "Music" / "Evening.mp3"
        path.parent.mkdir()
        values = {"title": title, "album": album, "artist": credit, "album_artist": credit}
        garbled = {key: text.encode().decode("latin1") for key, text in values.items()}
        path.write_bytes(id3_tag_bytes(garbled) + mpeg_frames(layer=3))
        service.add_root(path.parent)
        service.scan(roots=[path.parent])
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "recovery"),
                "review_garbled_letters": True,
                "research_punctuation": marks,
            }
        )
        with service.session_factory.begin() as session:
            record = InventoryRepository(session).get_by_path(path)
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="synthetic",
                duration_seconds=3.0,
                generated_at=now,
            )
        IdentificationService(
            session_factory=service.session_factory,
            acoustid=Catalog(),
            musicbrainz=Catalog(),
            now=lambda: now,
        ).identify(path)
        with service.session_factory() as session:
            (row,) = IdentificationReviewRepository(session).list_full_queue(processes=1)
            candidate = session.get(IdentificationCandidateModel, row.top_candidate_id)
            assert candidate.provider_release_id == release_id
            assert candidate.album_artist is None
            assert letter_bits(session, service._settings(), [row]) == 1
        song = {"inventory_id": record.id, "path": str(path), "candidate_id": row.top_candidate_id}
        preview = service.invoke(PREVIEW, {"songs": [song]})
        if marks == "plain":
            for key in ("album", "title"):
                values[key] = values[key].replace("\u2019", "'")
        assert {c["field"]: c["after"][0] for c in preview["items"][0]["changes"]} == values
        assert "album_artist" not in {
            c.field for c in _plan((service, path, song), ("album_artist",)).changes
        }
        # The album title was already repaired, with this user's choice of punctuation.
        result = service.invoke(
            EXECUTE, {"confirmation_id": preview["confirmation_id"], "selected_rows": [1, 2, 3]}
        )
        with service.session_factory() as session:
            rows = IdentificationReviewRepository(session).list_full_queue(processes=1)
            assert letter_bits(session, service._settings(), rows) == 1
        assert [c.field for c in _plan((service, path, song)).changes] == ["album_artist"]
        service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    finally:
        service.close()


@pytest.mark.parametrize("ending", ["space", "empty", "accent", "missing", "other"])
def test_scan_and_real_tag_agree_without_dropping_another_name(tmp_path, ending):
    from beatneat.application.letter_filter import letter_bits
    from beatneat.audio.synthetic_media import write_flac
    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.db.review_repository import IdentificationReviewRepository

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        path = tmp_path / "Music" / "Sun.flac"
        path.parent.mkdir()
        expected = "Città" if ending in ("accent", "missing") else NAMES["title"]
        before = expected.encode().decode("latin1")
        values = {
            "space": [before + " "],
            "empty": [before, ""],
            "accent": [before],
            "missing": [before.rstrip()],
            "other": [before, "Another title"],
        }[ending]
        write_flac(path, comments={"TITLE": values})
        original = path.read_bytes()
        service.add_root(path.parent)
        service.scan(roots=[path.parent])
        service.update_settings(
            {"backup_directory": str(tmp_path / "recovery"), "review_garbled_letters": True}
        )
        song = _research(service, path, "")
        with service.session_factory.begin() as session:
            session.scalar(select(IdentificationCandidateModel)).title = expected
            proof = session.scalar(select(ProviderResultModel))
            proof.payload = json.dumps(json.loads(proof.payload) | {"title": expected})
        preview = service.invoke(PREVIEW, {"songs": [song]})
        if ending in {"missing", "other"}:
            assert "confirmation_id" not in preview
            assert all("scan" not in row["reason"].lower() for row in preview["refusals"])
            assert path.read_bytes() == original
            return
        with service.session_factory() as session:
            rows = IdentificationReviewRepository(session).list_full_queue(processes=1)
            assert letter_bits(session, service._settings(), rows) == 1
        assert preview["status"] == "ready", preview
        result = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert read_editable_tags(path)["title"] == (expected,)
        service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
        assert path.read_bytes() == original
    finally:
        service.close()


@pytest.fixture
def two_songs(researched):
    service, first, args = researched
    second = first.with_name("Next.mp3")
    second.write_bytes(id3_tag_bytes(GARBLE) + mpeg_frames(layer=3, frames=125))
    service.scan(selected_files=[second])
    service.update_settings({"review_garbled_letters": True, "backup_strategy": "database_history"})
    return service, (first, second), [args, _research(service, second, "")]


@pytest.mark.parametrize("chosen", [[1], [1, 6]])
def test_activity_labels_the_real_repair_and_undo(two_songs, chosen):
    service, _paths, songs = two_songs
    preview = service.invoke(PREVIEW, {"songs": songs})
    receipt = service.invoke(
        EXECUTE, {"confirmation_id": preview["confirmation_id"], "selected_rows": chosen}
    )
    rows = service.invoke("history.activity", {})["entries"]
    (row,) = [r for r in rows if r["undo_operation_id"] == receipt["operation_id"]]
    assert row["title"] == "Garbled letters repaired"
    assert row["undo_operation"] == "library.tags.undo"
    service.invoke(row["undo_operation"], {"operation_id": row["undo_operation_id"]})
    # The Undo stands in the row of the repair, not in one of its own.
    rows = service.invoke("history.activity", {})["entries"]
    (row,) = [r for r in rows if "arbled letter" in r["title"]]
    assert (row["title"], row["outcome"]) == ("Garbled letters repaired", "undone")
    assert row["detail"].endswith("undone later") and row["undo_operation"] is None


def test_a_rolled_back_repair_never_promises_an_approval(two_songs, monkeypatch):
    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
    from beatneat.application.metadata_mutation import MetadataMutationExecutor

    service, paths, songs = two_songs
    originals = [p.read_bytes() for p in paths]
    apply = MetadataMutationExecutor.apply

    def fail_second(self, **kwargs):
        if kwargs["manifest"].source.path == paths[1]:
            raise OSError("second file unavailable")
        return apply(self, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_second)
    preview = service.invoke(PREVIEW, {"songs": songs})
    with pytest.raises(BulkMetadataMutationError) as error:
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert error.value.compensated
    assert [p.read_bytes() for p in paths] == originals
    assert "approv" not in str(error.value).lower()
    assert "Fix garbled letters" in str(error.value)


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing modes and read-only attribute")
@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("mode", ["exclusive", "share_read", "share_read_write", "read_only"])
def test_letters_name_the_song_held_open_or_read_only(two_songs, count, mode):
    import stat
    from contextlib import nullcontext

    from tests.unit.application.test_v0865_apply_safety import _held_open_by_another_program

    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.automation.tag_editor import LetterRepairChanged

    service, paths, songs = two_songs
    before = [path.read_bytes() for path in paths]
    held = paths[1]
    request = {"songs": songs[-count:]}
    preview = service.invoke(PREVIEW, request)
    if mode == "read_only":
        held.chmod(stat.S_IREAD)
        handle = nullcontext()
    else:
        share = {"exclusive": 0, "share_read": 1, "share_read_write": 3}[mode]
        handle = _held_open_by_another_program(held, share=share)
    try:
        with (
            handle,
            pytest.raises(
                (LetterRepairChanged, MetadataMutationError, BulkMetadataMutationError)
            ) as failure,
        ):
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    finally:
        if mode == "read_only":
            held.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert [path.read_bytes() for path in paths] == before
    error = failure.value
    if mode == "exclusive":
        assert isinstance(error, LetterRepairChanged)
        assert error.inventory_id == songs[1]["inventory_id"]
    else:
        if count == 2:
            assert isinstance(error, BulkMetadataMutationError)
            assert error.compensated and error.completed_members == 1
            assert "put back" in str(error)
        else:
            assert isinstance(error, MetadataMutationError)
        assert error.detail["os_error"]["winerror"] == 5
    reason = "read-only" if mode == "read_only" else "open in another program"
    assert reason in str(error) and held.name in str(error)
    assert "WinError" not in str(error) and "Errno" not in str(error)


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive sharing mode")
def test_letters_preview_names_a_song_another_program_holds_open(two_songs):
    from tests.unit.application.test_v0865_apply_safety import _held_open_by_another_program

    service, paths, songs = two_songs
    with _held_open_by_another_program(paths[1], share=0):
        preview = service.invoke(PREVIEW, {"songs": songs})
    assert preview["write_count"] == 1
    (refusal,) = preview["refusals"]
    assert refusal["reason"] == f"{paths[1].name} is open in another program."


@pytest.mark.parametrize("step", ["_create_or_reuse_verified_backup", "stage_id3_copy"])
def test_letters_only_attribute_a_busy_song_to_the_song_write(two_songs, monkeypatch, step):
    import errno

    from beatneat.application import metadata_mutation as mutation

    service, paths, songs = two_songs
    before = [path.read_bytes() for path in paths]

    def busy(*args, **kwargs):
        raise OSError(errno.EBUSY, "busy detail")

    for song, method in zip(songs, (step, "_replace_current_path_with_retry"), strict=True):
        preview = service.invoke(PREVIEW, {"songs": [song]})
        with (
            monkeypatch.context() as patch,
            pytest.raises(mutation.MetadataMutationError) as failure,
        ):
            patch.setattr(mutation, method, busy)
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert [path.read_bytes() for path in paths] == before
        assert failure.value.detail["os_error"]["errno"] == errno.EBUSY
        assert ("open in another program" in str(failure.value)) == (method != step)


@pytest.mark.parametrize("when", ["read_again", "open_to_write"])
def test_letters_name_a_song_that_becomes_busy_after_choice(two_songs, monkeypatch, when):
    import errno

    from beatneat.application import metadata_mutation as mutation
    from beatneat.automation import tag_editor

    service, paths, songs = two_songs
    held = paths[1]
    before = held.read_bytes()
    preview = service.invoke(PREVIEW, {"songs": songs[1:]})
    read = tag_editor._read_patch_tags
    calls = 0

    def busy(path, *args):
        nonlocal calls
        assert path == held
        calls += 1
        if when == "read_again" and calls == 1:
            return read(path, *args)
        raise OSError(errno.EBUSY, "busy detail", str(path))

    if when == "read_again":
        monkeypatch.setattr(tag_editor, "_read_patch_tags", busy)
        expected = tag_editor.LetterRepairChanged
    else:
        monkeypatch.setattr(mutation, "_open_stable_source_handle", busy)
        expected = mutation.MetadataMutationError
    with pytest.raises(expected) as error:
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert held.read_bytes() == before
    assert f"{held.name} is open in another program." in str(error.value)


def test_say_when_an_older_tag_will_remain(tmp_path):
    trailer = b"TAG" + b"Old title".ljust(125, b"\x00")
    path = tmp_path / "Music" / "Old.mp3"
    path.parent.mkdir()
    original = id3_tag_bytes(GARBLE) + mpeg_frames(layer=3) + trailer
    path.write_bytes(original)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(path.parent)
        service.scan(roots=[path.parent])
        service.update_settings(
            {"backup_directory": str(tmp_path / "recovery"), "review_garbled_letters": True}
        )
        song = _research(service, path, "")
        preview = service.invoke(PREVIEW, {"songs": [song]})
        assert preview["items"][0]["id3v1_unchanged"] is True
        assert "ID3v1" in preview["id3v1_note"]
        receipt = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert path.read_bytes().endswith(trailer)
        service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
        assert path.read_bytes() == original
    finally:
        service.close()


def test_one_grouped_undo_after_choosing_rows_for_two_songs(two_songs):
    from beatneat.audio.tag_editor import read_editable_tags

    service, paths, songs = two_songs
    plans = [_plan((service, path, song)) for path, song in zip(paths, songs, strict=True)]
    original = [p.read_bytes() for p in paths]
    preview = service.invoke(PREVIEW, {"songs": songs})
    assert preview["write_count"] == 2
    assert preview["backup_bytes"] == sum(map(len, original))
    assert [row["backup_bytes"] for row in preview["items"]] == list(map(len, original))
    assert [p.read_bytes() for p in paths] == original
    confirm = {"confirmation_id": preview["confirmation_id"]}
    with pytest.raises(ValueError):
        service.invoke("library.tags.apply", confirm)
    receipt = service.invoke(EXECUTE, confirm | {"selected_rows": [1, 7, 8]})
    assert receipt["written"] == 2 and receipt["undo_operation"] == "review.bulk_undo"
    assert len(receipt["backup_paths"]) == 2
    assert all(not Path(p).exists() for p in receipt["backup_paths"])
    for path, picked in zip(paths, ({"title"}, {"album", "album_artist"}), strict=True):
        tags = read_editable_tags(path)
        assert {name: tags[name] for name in NAMES} == {
            key: (name if key in picked else GARBLE[key],) for key, name in NAMES.items()
        }
    for path, song, plan in zip(paths, songs, plans, strict=True):
        remaining = _plan((service, path, song))
        assert remaining.run_id == plan.run_id and remaining.fingerprint_id == plan.fingerprint_id
        assert remaining.changes == (plan.changes[1:] if path == paths[0] else plan.changes[:2])
    service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert [p.read_bytes() for p in paths] == original
    assert [_plan((service, path, song)) for path, song in zip(paths, songs, strict=True)] == plans
    with pytest.raises(ValueError):
        service.invoke(EXECUTE, confirm | {"selected_rows": [2, 5]})


def test_verified_repair_and_undo_keep_the_open_proposal_through_recovery(researched, monkeypatch):
    from beatneat.application.file_projection import FileProjectionService
    from beatneat.db.review_repository import IdentificationReviewRepository

    service, path, args = researched
    service.update_settings({"review_garbled_letters": True})
    original = path.read_bytes()
    plan = _plan(researched)
    with service.session_factory() as session:
        before = IdentificationReviewRepository(session).list_full_queue(processes=1)
    preview = service.invoke(PREVIEW, {"songs": [args]})
    with monkeypatch.context() as patch:
        patch.setattr(FileProjectionService, "project", lambda *_: None)
        receipt = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    projection = FileProjectionService(session_factory=service.session_factory)
    assert projection.recover_pending().completed == 1
    assert projection.recover_pending().examined == 0
    with service.session_factory() as session:
        (row,) = IdentificationReviewRepository(session).list_full_queue(processes=1)
        assert row.top_candidate_id == args["candidate_id"]
        assert row.current_title == NAMES["title"]
    service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert path.read_bytes() == original
    assert _plan(researched) == plan
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue(processes=1) == before


@pytest.mark.parametrize("changed", ["editor", "run", "inventory", "fingerprint"])
def test_only_the_research_of_this_very_file_follows_a_tag_write(researched, monkeypatch, changed):
    """0.9.10: a proposal survives a write of the tag editor. One of another snapshot does not
    become the research of the file as it is now."""

    from beatneat.application.file_projection import FileProjectionService

    service, path, args = researched
    service.update_settings({"review_garbled_letters": True, "tag_editor_enabled": True})
    plan = _plan(researched)
    if changed == "editor":
        track = {
            "inventory_id": args["inventory_id"],
            "path": str(path),
            "actions": [{"field": "title", "action": "set", "value": NAMES["title"]}],
        }
        preview = service.invoke("library.tags.preview", {"tracks": [track]})
        service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    else:
        preview = service.invoke(PREVIEW, {"songs": [args]})
        with monkeypatch.context() as patch:
            patch.setattr(FileProjectionService, "project", lambda *_: None)
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        with service.session_factory.begin() as session:
            song = session.get(InventoryRecordModel, args["inventory_id"])
            if changed == "inventory":
                song.modified_time_ns += 1
            elif changed == "run":
                session.get(IdentificationRunModel, plan.run_id).source_size_bytes += 1
            else:
                song.current_fingerprint_id = None
        assert (
            FileProjectionService(session_factory=service.session_factory)
            .recover_pending()
            .completed
            == 1
        )
    with service.session_factory() as session:
        song = session.get(InventoryRecordModel, args["inventory_id"])
        run = session.get(IdentificationRunModel, plan.run_id)
        assert run is not None
        now = (song.size_bytes, song.modified_time_ns)
        assert now == (path.stat().st_size, path.stat().st_mtime_ns)
        fits = (run.source_size_bytes, run.source_modified_time_ns) == now
        assert song.current_identification_run_id == (None if changed == "run" else plan.run_id)
        assert fits == (changed in {"editor", "fingerprint"})
        assert (song.current_fingerprint_id is None) == (changed == "fingerprint")


def test_excluding_a_song_spends_entire_preview_and_keeps_other_song_untouched(two_songs):
    service, paths, songs = two_songs
    original = [p.read_bytes() for p in paths]
    preview = service.invoke(PREVIEW, {"songs": songs})
    confirm = {"confirmation_id": preview["confirmation_id"]}
    receipt = service.invoke(EXECUTE, confirm | {"selected_rows": [5]})
    assert receipt["written"] == 1 and receipt["undo_operation"] == "review.undo"
    assert paths[0].read_bytes() == original[0]
    with pytest.raises(ValueError, match="already confirmed"):
        service.invoke(EXECUTE, confirm | {"selected_rows": [1]})
    service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert [p.read_bytes() for p in paths] == original


def test_only_exact_unique_field_rows_and_one_proposal_per_song(two_songs):
    service, paths, songs = two_songs
    original = [p.read_bytes() for p in paths]
    for bad in ([], songs * 129, [songs[0], songs[0]], [songs[0] | {"title": "Other"}]):
        with pytest.raises(ValueError):
            service.invoke(PREVIEW, {"songs": bad})
    preview = service.invoke(PREVIEW, {"songs": songs})
    for rows in ([], [1, 1], [-1], [0], [9], [True], ["2"], [1, 4], [3, 8]):
        with pytest.raises(ValueError):
            service.invoke(
                EXECUTE, {"confirmation_id": preview["confirmation_id"], "selected_rows": rows}
            )
    assert [p.read_bytes() for p in paths] == original


@pytest.mark.parametrize("changed", ["file", "proof"])
def test_name_changed_song_before_writing_anything(two_songs, changed):
    service, paths, songs = two_songs
    preview = service.invoke(PREVIEW, {"songs": songs})
    if changed == "file":
        data = paths[1].read_bytes()
        paths[1].write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    else:
        with service.session_factory.begin() as session:
            song = session.get(InventoryRecordModel, songs[1]["inventory_id"])
            song.current_identification_run_id = None
    original = [p.read_bytes() for p in paths]
    with pytest.raises(ValueError, match=r"Next\.mp3"):
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert [p.read_bytes() for p in paths] == original
    assert not any(Path(item["backup_path"]).exists() for item in preview["items"])


def _song(path: Path, version: int) -> None:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4

    from beatneat.audio.synthetic_media import (
        write_flac,
        write_m4a,
        write_ogg_opus,
        write_ogg_vorbis,
        write_wma,
    )

    path.parent.mkdir()
    suffix = path.suffix
    if suffix in {".mp2", ".mp3"}:
        path.write_bytes(id3_tag_bytes(GARBLE) + mpeg_frames(layer=2 if suffix == ".mp2" else 3))
        ID3(path).save(path, v2_version=version)
    elif suffix in {".mp4", ".m4a"}:
        audio = MP4(write_m4a(path))
        if audio.tags is None:
            audio.add_tags()
        for key, text in zip(("©nam", "©ART", "©alb", "aART"), GARBLE.values(), strict=True):
            audio[key] = [text]
        audio.save()
    elif suffix == ".wma":
        write_wma(path, tags=GARBLE)
    else:
        writer = {".flac": write_flac, ".ogg": write_ogg_vorbis, ".opus": write_ogg_opus}[suffix]
        writer(path, comments={k.upper().replace("_", ""): [v] for k, v in GARBLE.items()})


@pytest.mark.parametrize(
    ("suffix", "version"),
    [(suffix, version) for suffix in (".mp2", ".mp3") for version in (3, 4)]
    + [(suffix, 0) for suffix in (".m4a", ".mp4", ".flac", ".ogg", ".opus", ".wma")],
)
def test_native_repair_four_scripts_and_exact_undo(tmp_path, suffix, version):
    from beatneat.audio.tag_editor import read_editable_tags

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        path = tmp_path / "Music" / ("Song" + suffix)
        _song(path, version)
        original = path.read_bytes()
        service.add_root(path.parent)
        service.scan(roots=[path.parent])
        service.update_settings(
            {"backup_directory": str(tmp_path / "recovery"), "review_garbled_letters": True}
        )
        song = _research(service, path, "")
        preview = service.invoke(PREVIEW, {"songs": [song]})
        assert path.read_bytes() == original
        if suffix == ".wma":
            assert "not supported" in preview["refusals"][0]["reason"]
            assert "confirmation_id" not in preview
            return
        assert preview["status"] == "ready", preview["refusals"]
        plan = _plan((service, path, song))
        assert len(preview["items"][0]["changes"]) == 4
        receipt = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert Path(receipt["backup_paths"][0]).read_bytes() == original
        tags = read_editable_tags(path)
        assert {name: tags[name] for name in NAMES} == {
            key: (value,) for key, value in NAMES.items()
        }
        service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
        assert path.read_bytes() == original
        assert _plan((service, path, song)) == plan
    finally:
        service.close()


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_one_manual_write_exact_preview_retained_backup_and_undo(researched, strategy):
    from mutagen.id3 import ID3

    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.automation.runs import NOT_RUNNABLE

    service, path, args = researched
    before = path.read_bytes()
    with pytest.raises(ValueError, match="off"):
        service.invoke(PREVIEW, {"songs": [args]})
    assert PREVIEW in NOT_RUNNABLE and EXECUTE not in NOT_RUNNABLE
    service.update_settings({"review_garbled_letters": True, "backup_strategy": strategy})
    preview = service.invoke(PREVIEW, {"songs": [args]})
    assert path.read_bytes() == before and preview["write_count"] == 1
    assert preview["proof"] == "The saved research for this song writes the name this way."
    assert preview["backup_bytes"] == len(before)
    if strategy == "full_file":
        assert preview["backup_drive"] in preview["backup_note"]
        assert preview["backup_size"] in preview["backup_note"]
    else:
        assert "keeps the old tags" in preview["backup_note"]
    assert preview["items"][0]["changes"] == [
        {"field": field, "before": [GARBLE[field]], "after": [name]}
        for field, name in NAMES.items()
    ]
    confirm = {"confirmation_id": preview["confirmation_id"]}
    with pytest.raises(ValueError, match="preview"):
        service.invoke("library.tags.apply", confirm)
    with pytest.raises(ValueError):
        service.invoke(EXECUTE, confirm | {"title": "Arbitrary text"})
    assert path.read_bytes() == before
    receipt = service.invoke(EXECUTE, confirm)
    assert receipt["written"] == 1 and receipt["undo_operation"] == "review.undo"
    backup = Path(receipt["backup_paths"][0])
    if strategy == "full_file":
        assert backup.read_bytes() == before
    else:
        assert not backup.exists()
    tags = read_editable_tags(path)
    assert {name: tags[name] for name in NAMES} == {name: (text,) for name, text in NAMES.items()}
    assert ID3(path)["TXXX:My field"].text == ["Keep"]
    assert ID3(path).version[1] == 3
    with service.session_factory() as session:
        assert session.scalar(select(InventoryRecordModel)).review_state != "approved"
    with pytest.raises(ValueError, match="preview"):
        service.invoke(EXECUTE, confirm)
    service.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert path.read_bytes() == before


def test_no_editor_or_caller_supplied_text_can_run_as_a_letter_repair(researched):
    service, path, args = researched
    before = path.read_bytes()
    service.update_settings({"tag_editor_enabled": True})
    with pytest.raises(ValueError, match="off"):
        service.invoke(PREVIEW, {"songs": [args]})
    service.update_settings({"review_garbled_letters": True})
    actions = [{"field": "title", "action": "set", "value": "Arbitrary text"}]
    with pytest.raises(ValueError):
        service.invoke(PREVIEW, {"songs": [args | {"actions": actions}]})
    with pytest.raises(ValueError):
        service.invoke(PREVIEW, {"songs": [args | {"keep": ["genre"]}]})
    preview = service.invoke(
        "library.tags.preview",
        {"tracks": [{"inventory_id": args["inventory_id"], "path": str(path), "actions": actions}]},
    )
    with pytest.raises(ValueError, match="preview"):
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert path.read_bytes() == before


def test_server_reports_progress_without_repeating_or_resuming_a_letter_write(two_songs):
    from beatneat.automation.desktop_server import LONG_PREVIEW_TIMEOUT_SECONDS, DesktopServer
    from beatneat.ui.tool_server_service import ToolServerService

    service, paths, songs = two_songs
    original = [path.read_bytes() for path in paths]
    calls = []

    class Server:
        run_operation = DesktopServer.run_operation

        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, timeout))
            return service.invoke(operation, arguments)

        def submit(self, operation, arguments):
            calls.append((operation, "run"))
            return service.submit_operation_run(operation, arguments)

        def get(self, run_id, **kwargs):
            return service.get_operation_run(run_id, **kwargs)

    workflow = ToolServerService(service, Server())
    preview = workflow.invoke(PREVIEW, {"songs": songs})
    confirm = {"confirmation_id": preview["confirmation_id"], "selected_rows": [1, 5]}
    result = workflow.invoke(EXECUTE, confirm)
    assert calls == [(PREVIEW, LONG_PREVIEW_TIMEOUT_SECONDS), (EXECUTE, "run")]
    (run,) = service.list_operation_runs(operation=EXECUTE)["runs"]
    final = service.get_operation_run(run["run_id"])
    assert final["status"] == "completed" and final["progress"]["done"] == 2
    assert final["progress"]["total"] == 2 and not final["controls"]["resume"]
    assert result["written"] == 2
    with pytest.raises(ValueError):
        workflow.invoke(EXECUTE, confirm)
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert [path.read_bytes() for path in paths] == original


def test_changed_proof_is_structured_in_http_and_the_server_run(two_songs):
    from fastapi import HTTPException

    from beatneat.automation.api import _refusals_as_400
    from beatneat.automation.desktop_server import DesktopServer
    from beatneat.automation.tag_editor import LetterRepairChanged

    service, paths, songs = two_songs
    original = [path.read_bytes() for path in paths]
    preview = service.invoke(PREVIEW, {"songs": songs})
    confirm = {"confirmation_id": preview["confirmation_id"]}
    with service.session_factory.begin() as session:
        song = session.get(InventoryRecordModel, songs[1]["inventory_id"])
        song.current_identification_run_id = None
    with pytest.raises(HTTPException) as refused:
        _refusals_as_400(lambda: service.invoke(EXECUTE, confirm))
    assert refused.value.status_code == 409
    detail = refused.value.detail
    assert detail["error"] == "letter_repair_changed"
    assert detail["inventory_id"] == songs[1]["inventory_id"]

    class Server:
        def submit(self, operation, arguments):
            return service.submit_operation_run(operation, arguments)

        def get(self, run_id, **kwargs):
            return service.get_operation_run(run_id, **kwargs)

    with pytest.raises(LetterRepairChanged) as changed:
        DesktopServer.run_operation(Server(), EXECUTE, confirm, progress=lambda *_: None)
    assert changed.value.inventory_id == detail["inventory_id"]
    assert [path.read_bytes() for path in paths] == original


@pytest.mark.parametrize(
    "changed", ["switch", "lock", "file", "research", "latest", "denied", "hold", "reject"]
)
def test_a_change_before_confirmation_refuses_the_whole_song(researched, changed):
    import os

    service, path, args = researched
    service.update_settings({"review_garbled_letters": True})
    preview = service.invoke(PREVIEW, {"songs": [args | {"keep": ["artist"]}]})
    assert [row["field"] for row in preview["items"][0]["changes"]] == [
        "title",
        "album",
        "album_artist",
    ]
    match changed:
        case "switch":
            service.update_settings({"review_garbled_letters": False})
        case "lock":
            service.update_settings({"field_policy_title": "never_change"})
        case "file":
            stat = path.stat()
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        case "research":
            with service.session_factory.begin() as session:
                session.scalar(select(InventoryRecordModel)).current_identification_run_id = None
        case "latest":
            with service.session_factory.begin() as session:
                session.scalar(select(IdentificationCandidateModel)).title = "Another proposal"
        case "denied":
            with service.session_factory.begin() as session:
                session.scalar(select(InventoryRecordModel)).review_state = "rejected"
        case "hold":
            service.record_reviewer_decision(path, kind="hold", note="Thank you for waiting.")
        case "reject":
            service.record_reviewer_decision(
                path, kind="reject", release_id=preview["release_id"], note="Other release."
            )
    unchanged = path.read_bytes()
    with pytest.raises(ValueError):
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert path.read_bytes() == unchanged
    assert not Path(preview["items"][0]["backup_path"]).exists()


@pytest.mark.parametrize(
    "researched", ["missing", "manual", "echo", "malformed", "stale", ""], indirect=True
)
def test_no_suggestion_when_unproven_or_locked(researched, request):
    service, path, args = researched
    before = path.read_bytes()
    service.update_settings({"review_garbled_letters": True})
    keep = [] if request.node.callspec.params["researched"] else list(NAMES)
    preview = service.invoke(PREVIEW, {"songs": [args | {"keep": keep}]})
    assert preview["items"] == [] and "confirmation_id" not in preview
    assert all(text not in str(preview) for text in NAMES.values())
    assert path.read_bytes() == before
