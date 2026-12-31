"""A verified tag write consumes only its own decision."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.automation import test_mood_operations as mood_tests
from tests.unit.automation.test_v08xp2_genre_repair import _copy
from tests.unit.automation.test_v08xp2_genre_repair import library as library
from tests.unit.automation.test_v092_rename_recording import _rename

from beatneat.db.models import InventoryRecordModel as Song
from beatneat.db.repositories import InventoryRepository
from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements

mood_library = mood_tests.library


def _prepare(service, path):
    from tests.unit.automation.test_v0910r_leveling_review import _Run

    from beatneat.application.metadata_mutation import capture_file_identity
    from beatneat.audio.loudness import LoudnessMeasurement
    from beatneat.automation.audio_leveling_operations import MeasuredLevel

    # Leveling readings belong to the original run. They are never a new write plan.
    run = _Run(service, path.parent)
    run.begin()
    run.rows.append(
        MeasuredLevel(
            source=path,
            identity=capture_file_identity(path),
            status="measured",
            loudness=LoudnessMeasurement(((-20000, 8),), 0.5),
            integrated_lufs=-20,
            codec="mp3",
        )
    )
    run.save(0, 1)
    with service.session_factory.begin() as session:
        song = session.scalar(select(Song).where(Song.path == str(path)))
        song.review_state = "not_ready"
        song.identification_state = "unresolved"
        song.candidate_count = 0
        song.duration_seconds = 3.5
        song.audio_integrity_state = "pass"
        assert TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    song.id,
                    song.size_bytes,
                    song.modified_time_ns,
                    "measured",
                    bpm=123,
                    initial_key="Am",
                )
            ],
            run_id=None,
        )
        return song.id


def _facts(service, key):
    from beatneat.application.duplicate_service import DuplicateAnalysisService
    from beatneat.db.audio_leveling_repository import AudioLevelingStore

    assert AudioLevelingStore(service.session_factory).levels("a" * 32)[1] == [-20]
    assert DuplicateAnalysisService(service.session_factory).count_groups() == 1
    with service.session_factory() as session:
        song = session.get(Song, key)
        measure = TrackMeasurements(session).tempo_for_path(Path(song.path))
        return (
            song.fingerprint_state,
            song.current_fingerprint_id,
            song.fingerprint_duration_seconds,
            song.current_identification_run_id,
            song.duration_seconds,
            song.audio_integrity_state,
            measure and (measure.bpm, measure.initial_key),
            len(
                session.scalars(
                    select(Song.id).where(
                        Song.current_fingerprint_id == song.current_fingerprint_id,
                        Song.fingerprint_state == "ready",
                    )
                ).all()
            ),
        )


@pytest.mark.parametrize("writer", ["genre", "rename"])
def test_sound_survives_without_a_proposal(library, writer):
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock Music", identify=True)
    key = _prepare(service, path)
    original = _facts(service, key)
    assert original[0] == "ready" and original[3] and original[-1] == 2
    assert original[-2] == (123, "Am")
    if writer == "rename":
        _, operation = _rename(service, path)
        assert _facts(service, key) == original
        service.undo_filename_rename(operation)
    else:
        plan = service.plan_genre_repair()
        preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[path])
        result = service.execute_genre_repair(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert result["written"] == 1
        assert _facts(service, key) == original
        assert service.undo_genre_repair(result["batches"][0]["undo_operation_id"])["restored"]
    assert _facts(service, key) == original


@pytest.mark.parametrize("known", [True, False])
def test_outside_tag_change(library, known):
    from tests.unit.automation.test_v08xp2_genre_repair import _tagged

    from beatneat.application.file_checks import FileCheckMemory, identity_of
    from beatneat.audio.media import media_audio_payload_digest

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock Music", identify=True)
    key = _prepare(service, path)
    original = _facts(service, key)
    if known:
        memory = FileCheckMemory(service.session_factory, may_store=True)
        assert memory.remember(
            str(path),
            "audio_payload",
            {"digest": media_audio_payload_digest(path).hex()},
            identity_of(str(path)),
        )
        memory.flush()
    _tagged(path, "Other")
    service.scan(selected_files=[path])
    if known:
        assert _facts(service, key) == original
        _tagged(path, "Another")
        service.scan(selected_files=[path])
        assert _facts(service, key) == original
    else:
        with service.session_factory() as session:
            song = session.get(Song, key)
            assert song.current_fingerprint_id is None
            assert song.fingerprint and song.fingerprint_state == "not_started"
            assert path in InventoryRepository(session).list_pending_fingerprint_paths()


def test_review_apply_consumes_only_approval(library):
    from tests.unit.automation.test_v0861_repair_on_apply import _apply

    from beatneat.db.review_repository import IdentificationReviewRepository

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    with service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(path)
    key = _prepare(service, path)
    with service.session_factory.begin() as session:
        row = session.get(Song, key)
        row.review_state = "required"
        row.candidate_count = 1
    service.approve(path, item.top_candidate_id)
    original = _facts(service, key)
    result = _apply(service, path, item.top_candidate_id)
    assert _facts(service, key) == original
    service.undo_review_apply(result["operation_id"])
    assert _facts(service, key) == original


def test_all_transaction_receipts_carry_the_same_sound(library, monkeypatch):
    """Feed each writer through the projection and Undo boundary with a synthetic receipt."""
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key = _prepare(service, path)
    original = _facts(service, key)
    for name in _receipt_changes(service, path, key, monkeypatch):
        assert _facts(service, key) == original, name


def _receipt_changes(service, path, key, monkeypatch):
    """Isolate projection from the individual writers, using distinct synthetic tag bytes."""
    import os
    from types import SimpleNamespace
    from uuid import uuid4

    from mutagen.id3 import APIC, ID3, TXXX
    from tests.unit.automation.test_v0752_reviewer_artwork import _image

    from beatneat.application import file_projection
    from beatneat.application.metadata_mutation import capture_source_identity
    from beatneat.db.file_transaction_repository import FileTransactionEvent
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS

    projection = file_projection.FileProjectionService(session_factory=service.session_factory)
    monkeypatch.setattr(projection._event_store, "append_in_session", lambda *args, **kwargs: None)
    for name in sorted(TRANSACTION_ONLY_PROVIDERS | {"mood", "letters", "cover", "release fill"}):
        before = capture_source_identity(path)
        original = path.read_bytes()
        tags = ID3(path)
        if name == "cover":
            tags.add(APIC(type=3, mime="image/jpeg", data=_image("JPEG", size=(96, 72))))
        else:
            tags.add(TXXX(encoding=3, desc="Fixture", text=[name]))
        tags.save(path)
        after = capture_source_identity(path)
        assert after.sha256_hex != before.sha256_hex
        if name == "cover":
            for left, right in ((before, after), (after, before)):
                if right is before:
                    path.write_bytes(original)
                    os.utime(path, ns=(path.stat().st_atime_ns, before.modified_time_ns))
                with service.session_factory.begin() as session:
                    InventoryRepository(session).project_artwork_source_identity(
                        path=path,
                        previous=(left.size_bytes, left.modified_time_ns),
                        size_bytes=right.size_bytes,
                        modified_time_ns=right.modified_time_ns,
                        status="ok",
                        hashes=(left.sha256_hex, right.sha256_hex),
                    )
                yield name
            continue
        writer = {
            "mood": "musical-tags",
            "letters": "tag-editor",
            "release fill": "tag-editor",
        }.get(name, name)
        decision = str(uuid4())
        now = datetime.now(UTC)
        with service.session_factory.begin() as session:
            session.add(
                ReviewDecisionModel(
                    id=decision,
                    batch_id=str(uuid4()),
                    inventory_record_id=key,
                    candidate_id=writer + ":one",
                    path=str(path),
                    provider=writer,
                    decision="approved",
                    proposed_title="Song",
                    proposed_artist="Artist",
                    keep_current_filename=True,
                    provider_recording_id="1" if writer == "lrclib-lyrics" else None,
                    proposed_lyrics="Text" if writer == "lrclib-lyrics" else None,
                    confidence_score=1.0,
                    decided_at=now,
                    origin="manual",
                )
            )
        receipt = SimpleNamespace(
            source_path=path,
            target_path=path,
            before=before,
            after=after,
            manifest=SimpleNamespace(
                decision_id=decision,
                managed_values=SimpleNamespace(
                    letter_run_id="letters" if name == "letters" else None,
                    tag_patch=SimpleNamespace(release_fill=True)
                    if name == "release fill"
                    else None,
                ),
            ),
        )
        monkeypatch.setattr(
            file_projection, "receipt_from_event", lambda *args, r=receipt, **kwargs: r
        )
        op = uuid4().hex
        projection._project_atomically(
            FileTransactionEvent(1, op, 1, None, "file_apply", "FILESYSTEM_COMMITTED", {}, now)
        )
        yield name
        parent = FileTransactionEvent(2, op, 2, None, "file_apply", "COMMITTED", {}, now)
        monkeypatch.setattr(projection._event_store, "load_transaction", lambda _, p=parent: [p])
        path.write_bytes(original)
        projection._project_atomically(
            FileTransactionEvent(
                3, uuid4().hex, 1, op, "file_undo", "FILESYSTEM_COMMITTED", {}, now
            )
        )
        yield name


def _identify(service, path):
    from tests.unit.automation.test_v08xp2_genre_repair import _Fingerprints

    from beatneat.application import uat_seed
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.application.identification_service import IdentificationService

    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(path)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(path)


def test_real_bpm_and_key_retain_a_finished_group(library):
    from mutagen.id3 import ID3
    from tests.unit.automation.tempo_key_songs import TempoSongs
    from tests.unit.automation.test_v0910r_tempo_key_review import _preview

    seeded, service = library
    songs = TempoSongs(service, seeded.source_path)
    path = songs.song("Morning.mp3", bpm=123.0, key="A minor")
    songs.finish()
    _identify(service, path)
    key = _prepare(service, path)
    original = _facts(service, key)
    plan = _preview(songs, path, existing="replace")
    result = service.invoke(
        "library.tempo_key.batch.execute", {"confirmation_id": plan["confirmation_id"]}
    )["result"]
    assert result["written_count"] == 1
    assert str(ID3(path)["TBPM"]) == "123" and "TKEY" in ID3(path)
    assert _facts(service, key) == original
    service.invoke("review.undo", {"operation_id": result["items"][0]["operation_id"]})
    assert "TBPM" not in ID3(path)
    assert _facts(service, key) == original


def test_outside_change_uses_the_saved_comparison(library):
    from tests.unit.automation.test_v08xp2_genre_repair import _tagged

    from beatneat.audio.media import media_audio_payload_digest
    from beatneat.db.file_comparisons import path_key

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock Music", identify=True)
    key = _prepare(service, path)
    original = _facts(service, key)
    with service.session_factory.begin() as session:
        song = session.get(Song, key)
        session.connection().exec_driver_sql(
            "INSERT INTO file_comparisons(inventory_record_id,path_key,size_bytes,modified_time_ns,"
            "audio_sha256,audio_version,audio_at_ns,checked_at_ns,outcome,generation)"
            " VALUES(?,?,?,?,?,1,1,1,'audio_same',1)",
            (
                key,
                path_key(song.normalized_path),
                song.size_bytes,
                song.modified_time_ns,
                media_audio_payload_digest(path),
            ),
        )
    _tagged(path, "Changed")
    service.scan(selected_files=[path])
    assert _facts(service, key) == original


@pytest.mark.parametrize("writer", ["mood", "leveling", "editor", "lyrics", "cover", "letters"])
def test_specialist_write_and_undo(mood_library, writer, monkeypatch):
    from tests.unit.automation import test_review_letters as letters
    from tests.unit.automation.test_review_lyrics import _enable, _execute, _preview
    from tests.unit.automation.test_v0752_reviewer_artwork import _image

    from beatneat.audio.loudness import LoudnessMeasurement
    from beatneat.audio.synthetic_media import id3_tag_bytes, mpeg_frames
    from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
    from beatneat.db.review_repository import IdentificationReviewRepository

    service, seeded = mood_library
    if writer in {"lyrics", "letters"}:
        path = seeded.media_directory / "Evening.mp3"
        fields = dict(title="A Lantern", artist="The Test Ensemble", album="Winter Sessions")
        path.write_bytes(
            id3_tag_bytes(letters.GARBLE if writer == "letters" else fields) + mpeg_frames(layer=3)
        )
        service.scan(selected_files=[path])
        _identify(service, path)
    else:
        path = _copy(service, seeded, "Songs", "Rock", identify=True)
    with service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(path)
    key = _prepare(service, path)
    if writer == "mood":
        with service.session_factory.begin() as session:
            session.get(Song, key).duration_seconds = 12.0
    if writer == "letters":
        from beatneat.db.models import IdentificationRunModel

        service.update_settings({"review_garbled_letters": True})
        with service.session_factory() as session:
            fingerprint = session.get(Song, key).current_fingerprint_id
        args = letters._research(service, path, "")
        with service.session_factory.begin() as session:
            song = session.get(Song, key)
            run = session.get(IdentificationRunModel, song.current_identification_run_id)
            song.current_fingerprint_id = run.fingerprint_id = fingerprint
    if writer == "cover":
        with service.session_factory.begin() as session:
            song = session.get(Song, key)
            song.review_state, song.candidate_count = "required", 1
    before = path.read_bytes()
    facts = _facts(service, key)
    undo = service.undo_review_apply
    if writer == "mood":
        preview = service.invoke("library.mood.preview", {"path": str(path)})
        result = service.invoke(
            "library.mood.execute",
            {"path": str(path), "confirmation_id": preview["confirmation_id"]},
        )
        operation = result["operation_id"]
    elif writer == "leveling":
        service.update_settings({"loudness_tags_enabled": True})
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "fixture"
        )
        preview = service.preview_loudness_tags([path])
        result = service.execute_loudness_tags([path], confirmation_id=preview["confirmation_id"])
        operation = result["units"][0]["file_operation_ids"][0]
    elif writer == "letters":
        preview = service.invoke(letters.PREVIEW, {"songs": [args]})
        result = service.invoke(letters.EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        operation = result["operation_id"]
        with service.session_factory() as session:
            assert not IdentificationReviewRepository(session).get_queue_item(path).own_edits
    elif writer == "editor":
        service.update_settings({"tag_editor_enabled": True})
        editor = TagEditorOperations(service)
        track = TagEditTrack.model_validate(
            dict(
                inventory_id=key,
                path=str(path),
                actions=[dict(action="set", field="title", value="Afternoon")],
            )
        )
        preview = editor.preview_tracks([track], source="editor")
        result = editor.execute(preview["confirmation_id"], source="editor")
        operation = result["operation_id"]
    elif writer == "lyrics":
        _enable(service, monkeypatch)
        preview = _preview(service, path)
        operation = _execute(service, path, preview["confirmation_id"])["operation_id"]
    else:
        photo = path.with_name("Front.jpeg")
        photo.write_bytes(_image("JPEG", size=(96, 72)))
        candidate = item.top_candidate_id
        preview = service.preview_artwork_embed(
            path, candidate, image_path=str(photo), scope="exact"
        )
        operation = service.execute_artwork_embed(
            path,
            candidate,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )["operation_id"]
        undo = service.undo_artwork
    assert path.read_bytes() != before
    assert _facts(service, key) == facts
    if writer in {"editor", "letters"}:
        service.invoke(result["undo_operation"], {"operation_id": operation})
    else:
        undo(operation)
    assert path.read_bytes() == before
    assert _facts(service, key) == facts


@pytest.mark.parametrize("writer", ["release", "credits", "comments"])
def test_repairs_keep_the_recording_and_saved_readings(tmp_path, monkeypatch, writer):
    from contextlib import closing

    from mutagen.id3 import COMM, ID3
    from tests.unit.automation import test_v0750_release_identity as releases
    from tests.unit.automation import test_v0755_credits_repair_staging as credits
    from tests.unit.automation import test_v0757_comment_frames as comments

    from beatneat.application import uat_seed

    # Recreate each historical defect using the corresponding writer's fixtures.
    if writer == "comments":
        service, _, path = comments._written(tmp_path, monkeypatch)
        preview = service.preview_comment_frames_repair
        execute = service.execute_comment_frames_repair
        undo = service.undo_comment_frames_repair
    else:
        original = uat_seed._SYNTHETIC_WRITERS["mp3"]

        def old_tags(path):
            original(path)
            if writer == "release":
                releases.picard(path)
            else:
                tags = ID3(path)
                tags.add(COMM(encoding=0, lang="eng", desc="iTunNORM", text=[credits.ITUNNORM, ""]))
                tags.save(path, v2_version=4)

        monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", old_tags)
        if writer == "credits":
            service, path = credits._written(tmp_path, monkeypatch)
            preview = service.preview_credits_repair
            execute = service.execute_credits_repair
            undo = service.undo_credits_repair
        else:
            seed, service = releases._seed(tmp_path, "releases")
            path = seed.source_path
            releases._compilation_payload(service, seed.identification_run_id)
            with releases._pre_0750(monkeypatch):
                service.approve(path, seed.candidate_id)
                releases._apply(service, path, seed.candidate_id)
            preview = service.preview_release_id_repair
            execute = service.execute_release_id_repair
            undo = service.undo_release_id_repair
    with closing(service):
        before = path.read_bytes()
        other = path.with_name("Copy.mp3")
        other.write_bytes(before)
        service.scan(selected_files=[other])
        _identify(service, other)
        key = _prepare(service, path)
        facts = _facts(service, key)
        assert facts[0] == "ready" and facts[3] and facts[-1] == 2
        plan = preview(paths=[path])
        assert plan["file_count"] == 1
        result = execute(confirmation_id=plan["confirmation_id"], paths=[path])
        assert path.read_bytes() != before
        assert _facts(service, key) == facts
        undo(result["undo"]["operation_id"])
        assert path.read_bytes() == before
        assert _facts(service, key) == facts


def test_chosen_artist_spelling_is_a_hand_edit_and_keeps_sound(library):
    from beatneat.audio.synthetic_media import id3_tag_bytes, mpeg_frames
    from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
    from beatneat.db.own_edits import own_edits
    from beatneat.domain.artist_names import artist_spelling_key

    seed, service = library
    path = seed.media_directory / "Morning.mp3"
    fields = dict(title="Morning", artist="Quiet fox", album="Day", album_artist="Quiet fox")
    before = id3_tag_bytes(fields) + mpeg_frames(layer=3)
    path.write_bytes(before)
    service.scan(selected_files=[path])
    _identify(service, path)
    key = _prepare(service, path)
    facts = _facts(service, key)
    ArtistNameAuthorityStore(service.session_factory).set_override(
        artist_spelling_key("Quiet Fox"), "Quiet Fox"
    )
    args = dict(
        paths=[path], synchronize_plex=False, merge_plex_artists=False, merge_album_splits=False
    )
    plan = service.preview_artist_name_unify(**args)
    assert plan["file_count"] == 1
    result = service.execute_artist_name_unify(confirmation_id=plan["confirmation_id"], **args)
    assert _facts(service, key) == facts
    with service.session_factory() as session:
        song = session.get(Song, key)
        assert song.artist == "Quiet Fox"
        edited = own_edits(session, [song]).get(key, ())
    service.undo_artist_name_unify(result["operation_id"], synchronize_plex=False)
    assert path.read_bytes() == before
    assert _facts(service, key) == facts
    assert set(dict(edited)) == {"artist", "album_artist"}


def _record(session, way, song, path):
    """Record a verified write (or a rename) through each door that keeps the sound facts."""
    from beatneat.application.playlist_audio_facts import inspect_with_playlist_tags

    inventory = InventoryRepository(session)
    row = (song.size_bytes, song.modified_time_ns)
    now = {"size_bytes": row[0] + 10, "modified_time_ns": row[1] + 1_000}
    older = (row[0] - 10, row[1] - 1_000)  # the row missed a change before this write
    if way == "apply":
        inventory.project_committed_file(
            source_path=path, target_path=path, status="ok", verified_previous=row, **now
        )
    elif way in {"review", "review of an old row"}:
        song.review_state = "required"
        assert inventory.project_review_write(
            path=path,
            previous=row if way == "review" else older,
            inspection=inspect_with_playlist_tags(path),
            payload={},
            undo=None,
            **now,
        )
    elif way in {"cover", "cover of an old row"}:
        inventory.project_artwork_source_identity(
            path=path,
            previous=row if way == "cover" else older,
            status="ok",
            inspection=inspect_with_playlist_tags(path),
            **now,
        )
    elif way == "letters":
        assert inventory.project_unchanged_audio(path=path, previous=row, **now)
    else:
        inventory.relocate_filename_only(
            source_path=path, target_path=path.with_stem("Renamed"), previous=row, **now
        )


def _judge(service, key, *codes):
    findings = [{"code": code, "severity": "fail", "summary": code} for code in codes]
    with service.session_factory.begin() as session:
        song = session.get(Song, key)
        song.audio_integrity_state = "fail"
        song.audio_integrity_findings = json.dumps(findings)
        song.audio_integrity_summary = "Failed."


_DOORS = ("apply", "review", "cover", "letters", "rename")


@pytest.mark.parametrize("code", ["stale_inventory", "changed_during_audit"])
@pytest.mark.parametrize("way", [*_DOORS, "review of an old row", "cover of an old row"])
def test_a_check_that_only_missed_a_change_ends_with_the_write(library, way, code):
    """It said that the row was old, and called the song damaged after the row was right again."""
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key = _prepare(service, path)
    _judge(service, key, code)
    with service.session_factory.begin() as session:
        _record(session, way, session.get(Song, key), path)
    with service.session_factory() as session:
        song = session.get(Song, key)
        assert (song.audio_integrity_state, song.audio_integrity_findings) == ("not_checked", None)


@pytest.mark.parametrize("codes", [("parser_failed",), ("parser_failed", "stale_inventory")])
@pytest.mark.parametrize("way", _DOORS)
def test_a_check_that_found_damage_stays_through_a_write(library, way, codes):
    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock", identify=True)
    key = _prepare(service, path)
    _judge(service, key, *codes)
    with service.session_factory.begin() as session:
        _record(session, way, session.get(Song, key), path)
    with service.session_factory() as session:
        song = session.get(Song, key)
        assert song.audio_integrity_state == "fail"
        assert "parser_failed" in song.audio_integrity_findings


@pytest.mark.parametrize("code", ["stale_inventory", "parser_failed"])
def test_the_scan_that_a_check_asked_for_ends_it(library, code):
    """The same sound under other tags: the scan keeps what is known of the sound, no more."""
    from tests.unit.automation.test_v08xp2_genre_repair import _tagged

    from beatneat.application.file_checks import FileCheckMemory, identity_of
    from beatneat.audio.media import media_audio_payload_digest

    seeded, service = library
    path = _copy(service, seeded, "Songs", "Rock Music", identify=True)
    key = _prepare(service, path)
    memory = FileCheckMemory(service.session_factory, may_store=True)
    digest = {"digest": media_audio_payload_digest(path).hex()}
    assert memory.remember(str(path), "audio_payload", digest, identity_of(str(path)))
    memory.flush()
    _tagged(path, "Other")
    _judge(service, key, code)
    service.scan(selected_files=[path])
    with service.session_factory() as session:
        song = session.get(Song, key)
        assert song.fingerprint_state == "ready", "the same sound"
        assert song.audio_integrity_state == (
            "not_checked" if code == "stale_inventory" else "fail"
        )
