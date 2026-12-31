"""A verified tag or cover edit must not make a song new to the Library."""

from types import SimpleNamespace

import pytest
from mutagen.mp4 import MP4
from sqlalchemy import select, text
from tests.unit.application.test_v0910_sound_projection import _identify, _prepare, _receipt_changes
from tests.unit.automation.tempo_key_songs import TempoSongs
from tests.unit.automation.test_v0752_reviewer_artwork import _image
from tests.unit.automation.test_v08xp2_genre_repair import _copy, _tagged
from tests.unit.automation.test_v08xp2_genre_repair import library as library
from tests.unit.automation.test_v0910r_tempo_key_review import _preview

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.synthetic_media import write_m4a
from beatneat.automation import audio_leveling_operations, audio_leveling_writes
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.models import IdentificationCandidateModel as Candidate
from beatneat.db.models import IdentificationRunModel, InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.db.track_measurements import TrackMeasurements
from beatneat.domain.mood_measurements import AxisReading, MoodReading
from beatneat.ui.inventory_table_model import inventory_state_key


def _album(service, path):
    with service.session_factory() as session:
        row = InventoryRepository(session).get_by_path(path, with_applied=True)
    peer = SimpleNamespace(id=-1, path=path.with_name("Peer.mp3"))
    return inventory_state_key(row), service._full_auto_album_paths(
        [row, peer], [], {}, [], "", service._settings()
    )


def test_only_a_standing_filename_choice_holds_the_folder(library):
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    _, candidate = _seed(service, path, "required")
    for origin, keep in [("manual", True), ("full_auto", True), ("manual", False)]:
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(path, candidate),),
                origin=origin,
                values_by_candidate={
                    candidate: ReviewDecisionValues(
                        "Song",
                        "Artist",
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        keep_current_filename=keep,
                    )
                },
            )
        assert bool(_album(service, path)[1]) == (origin == "manual" and keep)
        with service.session_factory.begin() as session:
            assert IdentificationReviewRepository(session).withdraw_approval(path)
        assert _album(service, path) == ("ready", {})


def _replace_recording(path):
    from mutagen.id3 import ID3, TIT2

    old = media_audio_payload_digest(path)
    path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 180)
    tags = ID3()
    tags.add(TIT2(encoding=3, text="New recording"))
    tags.save(path)
    assert media_audio_payload_digest(path) != old


@pytest.mark.parametrize("review", [True, False])
def test_cover_preview_stops_before_a_replacement_recording(library, review):
    seeded, service = library
    path = _copy(service, seeded, "Album", "Rock", identify=True)
    _, candidate = _seed(service, path, "approved")
    photo = path.with_name("Front.jpeg")
    photo.write_bytes(_image("JPEG", size=(96, 72)))
    _replace_recording(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="changed since the last scan"):
        if review:
            service.preview_artwork_embed(path, candidate, scope="exact", image_path=photo)
        else:
            service.invoke(
                "artwork.cover_only.preview",
                {
                    "path": str(path),
                    "image_path": str(photo),
                    "scope": "exact",
                },
            )
    assert path.read_bytes() == before


def test_replaying_a_cover_receipt_for_different_audio_reopens_review(library):
    from beatneat.audio.media import inspect_media

    seeded, service = library
    path = _copy(service, seeded, "Album", "Rock", identify=True)
    key, candidate = _seed(service, path, "approved")
    _replace_recording(path)
    before = capture_source_identity(path)
    _tagged(path, "Folk")
    after = capture_source_identity(path)
    with service.session_factory.begin() as session:
        repo = InventoryRepository(session)
        inspection = inspect_media(path)
        repo.project_artwork_source_identity(
            path=path,
            size_bytes=after.size_bytes,
            modified_time_ns=after.modified_time_ns,
            status=inspection.status,
            previous=(before.size_bytes, before.modified_time_ns),
            inspection=inspection,
            hashes=(before.sha256_hex, after.sha256_hex),
        )
        repo.mark_inspected(path=path, **inspection.to_record())
    service.scan(selected_files=[path])
    with service.session_factory() as session:
        repo = InventoryRepository(session)
        song = session.get(InventoryRecordModel, key)
        assert song.review_state == "required" and song.fingerprint_state == "not_started"
        assert song.current_fingerprint_id is None
        assert session.get(Candidate, candidate).status == "proposed"
        assert repo.get_by_path(path).recording_check_pending
        assert path in repo.list_pending_fingerprint_paths()
        assert TrackMeasurements(session).tempo_for_path(path) is None
        assert (
            IdentificationReviewRepository(session).get_latest_decision(path).decision == "approved"
        )


@pytest.mark.parametrize("replace_audio", [False, True], ids=["outside-tags", "other-recording"])
def test_an_applied_name_and_badge_expire_on_a_scanned_change(library, replace_audio):
    from beatneat.application.file_checks import FileCheckMemory, identity_of

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    with service.session_factory() as session:
        candidate = IdentificationReviewRepository(session).get_queue_item(path).top_candidate_id
    service.approve(path, candidate, lock_filename=True)
    plan = service.preview_review_apply(path, candidate)
    service.execute_review_apply(
        path, candidate, confirmation_id=plan["confirmation_id"], synchronize_plex=False
    )
    badge, holds = _album(service, path)
    assert badge == "applied" and len(holds) == 2
    memory = FileCheckMemory(service.session_factory, may_store=True)
    assert memory.remember(
        str(path),
        "audio_payload",
        {"digest": media_audio_payload_digest(path).hex()},
        identity_of(str(path)),
    )
    memory.flush()
    with service.session_factory() as session:
        applied = InventoryRepository(session).pipeline_summary().applied
        count = IdentificationReviewRepository(session).count_applied()
    if replace_audio:
        _replace_recording(path)
    else:
        _tagged(path, "Folk")
    service.scan(selected_files=[path])
    badge, holds = _album(service, path)
    assert (badge == "applied", holds) == (False, {})
    with service.session_factory() as session:
        assert session.get(Candidate, candidate).status == "applied"
        assert InventoryRepository(session).get_by_path(path).outside_change_observed_at_ns
        assert InventoryRepository(session).pipeline_summary().applied == applied - 1
        assert IdentificationReviewRepository(session).count_applied() == count - 1


def _seed(service, path, state):
    with service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(path)
        candidate = item.top_candidate_id
    key = _prepare(service, path)
    with service.session_factory.begin() as session:
        song = session.get(InventoryRecordModel, key)
        song.review_state, song.candidate_count = "required", item.candidate_count
        review = IdentificationReviewRepository(session)
        if state == "approved":
            review.approve_candidate(path, candidate)
        elif state == "rejected":
            review.keep_unresolved(path, candidate, reason="Keep this version")
        MoodObservations(session).save(
            key,
            capture_source_identity(path),
            profile="fixture",
            reading=MoodReading(
                AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
            ),
        )
        session.execute(
            text(
                "INSERT INTO decode_verifications (normalized_path,path,size_bytes,"
                "modified_time_ns,verify_version,status,rules,header_wrong,measurement_document,"
                "findings_document,verified_at) SELECT normalized_path,path,size_bytes,"
                "modified_time_ns,'decode-verify-v3','verified','standard',0,'{}','[]',"
                "'2026-01-01T00:00:00+00:00' FROM inventory_records WHERE id=:key"
            ),
            {"key": key},
        )
    return key, candidate


def _snapshot(service, path, key):
    source = capture_source_identity(path)
    with service.session_factory() as session:
        song = session.get(InventoryRecordModel, key)
        run = session.get(IdentificationRunModel, song.current_identification_run_id)
        assert run is not None
        assert (song.size_bytes, song.modified_time_ns) == (
            source.size_bytes,
            source.modified_time_ns,
        )
        candidates = session.execute(
            select(Candidate.id, Candidate.status)
            .where(Candidate.identification_run_id == run.id)
            .order_by(Candidate.id)
        ).all()
        tempo = TrackMeasurements(session).tempo_for_path(path)
        mood = MoodObservations(session).for_exact_source(source)
        decoded = session.execute(
            text(
                "SELECT status,verified_at FROM decode_verifications WHERE normalized_path=:key "
                "AND size_bytes=:size AND modified_time_ns=:time"
            ),
            {"key": song.normalized_path, "size": song.size_bytes, "time": song.modified_time_ns},
        ).one_or_none()
        return {
            "payload": media_audio_payload_digest(path),
            "review": (song.review_state, song.unresolved_reason, song.candidate_count, candidates),
            "run": (run.id, song.identification_state, song.identified_at),
            "current": (run.source_size_bytes, run.source_modified_time_ns)
            == (song.size_bytes, song.modified_time_ns),
            "fingerprint": (song.fingerprint_state, song.current_fingerprint_id),
            "length": (song.duration_seconds, song.header_duration_seconds),
            "identification": (song.provider_lookup_state, song.confidence_score),
            "integrity": song.audio_integrity_state,
            "tempo": tempo and (tempo.bpm, tempo.initial_key),
            "mood": mood and (mood.review_id, mood.reading),
            "decoded": decoded,
            "loudness": AudioLevelingStore(service.session_factory).levels("a" * 32)[1],
        }


def _cover(service, path, candidate):
    photo = path.with_name("Front.jpeg")
    photo.write_bytes(_image("JPEG", size=(96, 72)))
    preview = service.preview_artwork_embed(path, candidate, image_path=str(photo), scope="exact")
    return service.execute_artwork_embed(
        path,
        candidate,
        image_path=str(photo),
        scope="exact",
        confirmation_id=preview["confirmation_id"],
    )["operation_id"]


@pytest.mark.parametrize("field", ["composer", "title"])
def test_only_an_edit_to_an_approved_value_reopens_it(library, field):
    from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key, candidate = _seed(service, path, "approved")
    expected = _snapshot(service, path, key)
    with service.session_factory() as session:
        approval = IdentificationReviewRepository(session).get_approved_decision(path, candidate)
        assert approval.proposed_composer is None and approval.proposed_title
    service.update_settings({"tag_editor_enabled": True})
    editor = TagEditorOperations(service)
    track = TagEditTrack.model_validate(
        dict(
            inventory_id=key,
            path=str(path),
            actions=[dict(action="set", field=field, value="Evening")],
        )
    )
    preview = editor.preview_tracks([track], source="editor")
    result = editor.execute(preview["confirmation_id"], source="editor")
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        item = review.get_queue_item(path)
        if field == "title":
            assert item.review_state == "required" and "Now changed" in item.reason
        else:
            assert review.get_approved_decision(path, candidate) == approval
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert _snapshot(service, path, key) == expected


def test_equal_size_and_time_still_bind_mood_to_the_new_bytes(library):
    from beatneat.application.file_checks import FileCheckMemory, identity_of
    from beatneat.db.models import TrackMoodObservationModel
    from beatneat.db.repositories import InventoryRepository

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key, _ = _seed(service, path, "required")
    source = capture_source_identity(path)
    memory = FileCheckMemory(service.session_factory, may_store=True)
    assert memory.remember(
        str(path), "file_sha256", {"digest": source.sha256_hex}, identity_of(str(path))
    )
    memory.flush()
    with service.session_factory.begin() as session:
        InventoryRepository(session).project_artwork_source_identity(
            path=path,
            status="ok",
            previous=(source.size_bytes, source.modified_time_ns),
            size_bytes=source.size_bytes,
            modified_time_ns=source.modified_time_ns,
            hashes=(source.sha256_hex, "f" * 64),
        )
        assert session.get(TrackMoodObservationModel, key).sha256 == "f" * 64
    assert memory.recall(str(path), "file_sha256")[0] is None


def test_new_m4a_proposal_survives_cover_then_bpm_and_undo(library):
    seeded, service = library
    songs = TempoSongs(service, seeded.source_path)
    path = write_m4a(songs.folder / "Rain.m4a", title="Rain")
    service.scan(selected_files=[path])
    _identify(service, path)
    key, candidate = _seed(service, path, "required")
    expected = _snapshot(service, path, key)
    cover = _cover(service, path, candidate)
    assert "covr" in MP4(path)
    assert _album(service, path) == ("ready", {})
    songs.heard.append(
        (
            path,
            {
                "status": "measured",
                "bpm": 123.0,
                "initial_key": "A minor",
                "analysed_seconds": 45.0,
                "windows_read": 3,
                "bpm_agreements": 3,
                "key_agreements": 3,
                "bpm_confidence": "supported",
                "decoder_windows": [{"start_seconds": 0.0}],
                "tag_comparison": {"current": {}, "proposed": {}},
            },
        )
    )
    songs.finish()
    plan = _preview(songs, path, existing="replace")
    result = service.invoke(
        "library.tempo_key.batch.execute", {"confirmation_id": plan["confirmation_id"]}
    )["result"]
    assert result["written_count"] == 1 and MP4(path)["tmpo"] == [123]
    assert _album(service, path) == ("ready", {})
    assert _snapshot(service, path, key) == expected
    service.invoke("review.undo", {"operation_id": result["items"][0]["operation_id"]})
    assert "tmpo" not in MP4(path)
    assert _album(service, path) == ("ready", {})
    assert _snapshot(service, path, key) == expected
    service.undo_artwork(cover)
    assert _snapshot(service, path, key) == expected
    assert _album(service, path) == ("ready", {})


@pytest.fixture
def meter(monkeypatch):
    monkeypatch.setattr(FfmpegCodec, "availability", lambda self: SimpleNamespace(ffmpeg="fixture"))
    monkeypatch.setattr(
        FfmpegCodec,
        "probe",
        lambda *a, **k: SimpleNamespace(codec_name="mp3", sample_rate=44100, channels=2),
    )
    monkeypatch.setattr(
        audio_leveling_operations,
        "measure_loudness",
        lambda *a, **k: LoudnessMeasurement(((-20000, 8),), 0.5),
    )
    monkeypatch.setattr(
        audio_leveling_writes,
        "decode_audio",
        lambda *a, **k: SimpleNamespace(clean=True, sha256="a" * 64, byte_count=100),
    )


def _level(service, path):
    request = {"scope": {"paths": [str(path)]}, "method": "tags", "missing_only": False}
    measured = service.invoke("library.leveling.measure", {"request": request})
    assert measured["status"] == "completed", measured.get("error")
    return service.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})


def test_a_second_stage_cannot_inherit_proof_for_other_audio(tmp_path):
    from beatneat.application import format_conversion_transactions as transactions
    from beatneat.application.metadata_mutation import capture_file_identity
    from beatneat.db.engine import create_database, create_session_factory

    engine = create_database(tmp_path / "test.sqlite")
    path = write_m4a(tmp_path / "First.m4a")
    try:
        tx = transactions.FormatConversionTransactions(create_session_factory(engine))
        work = tx.begin_leveling(
            capture_file_identity(path),
            path,
            recovery_root=tmp_path / "Recovery",
            run_id="1" * 32,
            operation_id="2" * 32,
        )

        def copy(source, stage):
            stage.write_bytes(source.read_bytes())
            return lambda: transactions.StageAudioProof("identical_pcm", "d" * 64)

        def different(_source, stage):
            write_m4a(stage, seconds=4.0)
            return lambda: transactions.StageAudioProof("identical_pcm", "d" * 64)

        first = tx.stage_prepared(work, copy)
        assert first.proof["audio_payload_sha256"] == media_audio_payload_digest(path).hex()
        last = tx.retag_prepared(first, different)
        assert last.error or "audio_payload_sha256" not in last.proof
    finally:
        engine.dispose()


def test_pcm_alone_cannot_carry_the_sound(library, meter, monkeypatch):
    from beatneat.application import format_conversion_transactions as transactions

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key, _ = _seed(service, path, "approved")
    preview = _level(service, path)
    # Simulate a different compressed stream despite matching decoder results.
    monkeypatch.setattr(
        transactions,
        "media_audio_payload_digest",
        lambda file: b"a" * 32 if file.name.startswith("original") else b"b" * 32,
    )
    result = service.invoke(
        "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
    )["result"]
    (item,) = result["items"]
    assert item["state"] == "COMMITTED"
    with service.session_factory() as session:
        song = session.get(InventoryRecordModel, key)
        assert song.current_fingerprint_id is None
        assert song.review_state == "approved"
        assert TrackMeasurements(session).tempo_for_path(path) is None


@pytest.mark.parametrize("state", ["required", "approved", "rejected"])
def test_every_tool_write_undo_and_write_again(library, meter, state, monkeypatch):
    """Exercise every transaction-only provider, covers and the separate leveling journal."""
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key, _ = _seed(service, path, state)
    before = path.read_bytes()
    expected = _snapshot(service, path, key)
    assert expected["review"][0] == state and expected["fingerprint"][0] == "ready"
    badge = {"required": "ready", "approved": "approved", "rejected": "unresolved"}[state]
    assert _album(service, path) == (badge, {})
    for repeat in range(2):
        with monkeypatch.context() as receipts:
            for writer in _receipt_changes(service, path, key, receipts):
                assert _snapshot(service, path, key) == expected, writer
                assert _album(service, path) == (badge, {}), writer
        preview = _level(service, path)
        result = service.invoke(
            "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
        )["result"]
        (item,) = result["items"]
        assert item["state"] == "COMMITTED", item
        assert path.read_bytes() != before
        assert _snapshot(service, path, key) == expected
        assert _album(service, path) == (badge, {})
        if not repeat:
            service.invoke("library.leveling.undo", {"operation_id": item["operation_id"]})
            assert path.read_bytes() == before
            assert _snapshot(service, path, key) == expected
            assert _album(service, path) == (badge, {})
