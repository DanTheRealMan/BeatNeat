"""Fill binds a named conductor to one current, approved recording and an empty field."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.test_classical_review_apply import _cache_recording, _execute, _preview
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor, cache_performance

from beatneat.application import release_fill
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.domain.artist_names import artist_spelling_key


@pytest.fixture
def origin():
    return "manual"


@pytest.fixture
def song(tmp_path, origin):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-fill")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id, decision_origin=origin)
        result = _execute(service, seed, _preview(service, seed))
        path = Path(result["target_path"])
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            approval = release_fill.decisions(session, {record.id: record})[record.id]
            recording = approval.provider_recording_id
            selection = {"tracks": [{"inventory_id": record.id, "path": str(path)}]}

        def save(**kwargs):
            _cache_recording(service, recording_id=recording, expired=True)
            with service.session_factory.begin() as session:
                cache_performance(
                    ProviderCacheRepository(session), recording, now=datetime.now(UTC), **kwargs
                )

        service.update_settings({"fill_missing_conductor": True})
        yield service, path, selection, save


def page(service, report, kind):
    result = service.invoke(
        batches.TAG_BATCH_ITEMS,
        {
            "confirmation_id": report.get("confirmation_id") or report["preview_id"],
            "kind": kind,
        },
    )
    (row,) = result["items"]
    assert "manifest" not in row
    assert row["notes"]["conductor"] == row["conductor"]["reason"]
    return row


def test_fill_distinguishes_absent_research_from_missing_and_ambiguous_credit(song):
    service, path, selection, save = song
    before = path.read_bytes()
    for roles, expected, group in (
        (None, "needs_research", "left_out"),
        ([], "unknown", "unchanged"),
        ([_conductor(attributes=["guest"])], "conflict", "left_out"),
    ):
        if roles is not None:
            save(relations=roles)
        report = preview(service, **selection)
        assert report["write_count"] == 0 and "confirmation_id" not in report
        assert report["needs_research_count"] == int(expected == "needs_research")
        assert report["conductor_counts"][expected] == 1
        assert page(service, report, group)["conductor"]["status"] == expected
    assert path.read_bytes() == before


def test_fill_unlinked_credit_is_visible_before_exactly_one_write_and_undo(song):
    service, path, selection, save = song
    before = path.read_bytes()
    save(relations=[_conductor(**{"target-credit": "M. Dahl"})])
    report = preview(service, **selection)
    assert report["fields_changed"] == {"conductor": 1}, report["left_out"]
    assert report["conductor_counts"] == {
        "ready": 1,
        "without_work": 1,
        "needs_research": 0,
        "retired": 0,
        "unknown": 0,
        "present": 0,
        "conflict": 0,
        "unsupported": 0,
        "excluded": 0,
        "manual": 1,
        "full_auto": 0,
        "unproven": 0,
    }
    row = page(service, report, "changes")
    assert row == report["items"][0]
    assert row["changes"] == [{"field": "conductor", "before": [], "after": ["Mira Dahl"]}]
    assert row["conductor"]["recording_id"] and not row["conductor"]["has_work"]
    assert "credited as M. Dahl" in row["conductor"]["reason"]
    assert path.read_bytes() == before
    result = apply(service, report)
    assert result["written"] == 1, result
    assert ID3(path)["TPE3"].text == ["Mira Dahl"]
    assert Path(row["backup_path"]).read_bytes() == before
    again = preview(service, **selection)
    assert again["write_count"] == 0 and again["conductor_counts"]["present"] == 1
    assert page(service, again, "unchanged")["conductor"]["existing"] == "Mira Dahl"
    service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
    assert path.read_bytes() == before


def test_credit_change_even_to_same_name_or_a_new_override_invalidates_preview(song):
    service, path, selection, save = song
    before = path.read_bytes()
    save()
    first = preview(service, **selection)
    assert first["conductor_counts"]["without_work"] == 0
    save(credited_name="M. Dahl")
    assert apply(service, first)["written"] == 0
    second = preview(service, **selection)
    store = ArtistNameAuthorityStore(service.session_factory)
    store.set_override(artist_spelling_key("Mira DAHL"), "Mira DAHL")
    assert apply(service, second)["written"] == 0
    pending = preview(service, **selection)
    assert pending["items"][0]["conductor"]["value"] == "Mira DAHL"
    service.update_settings({"fill_missing_conductor": False, "fill_missing_disc_titles": True})
    with pytest.raises(ValueError, match="changed"):
        apply(service, pending)
    off = preview(service, **selection)
    assert "conductor_counts" not in off and "conductor" not in off["fields_changed"]
    assert path.read_bytes() == before


def test_changed_evidence_just_before_binding_cannot_add_the_same_name(song, monkeypatch):
    from beatneat.automation import tag_editor

    service, path, selection, save = song
    original = path.read_bytes()
    save()
    report = preview(service, **selection)
    bind = tag_editor.TagEditorOperations._bind
    called = []

    def change_and_bind(*args, **kwargs):
        called.append(True)
        save(credited_name="M. Dahl")
        return bind(*args, **kwargs)

    monkeypatch.setattr(tag_editor.TagEditorOperations, "_bind", change_and_bind)
    result = apply(service, report)
    assert called == [True] and result["written"] == 0
    assert path.read_bytes() == original and not Path(report["items"][0]["backup_path"]).exists()


@pytest.mark.parametrize("origin", ["manual", "full_auto"])
def test_manual_filter_is_bound_to_the_preview_of_a_proven_recording(song, origin):
    from beatneat.automation.release_fill import PREVIEW

    service, path, selection, save = song
    original = path.read_bytes()
    save()
    with pytest.raises(ValueError):
        service.invoke(PREVIEW, {**selection, "conductor_only_manual": "false"})
    report = preview(service, **selection)
    assert report["conductor_only_manual"] is False
    assert report["conductor_counts"][origin] == report["write_count"] == 1
    assert page(service, report, "changes")["conductor"]["approval"] == origin
    filtered = preview(service, **selection, conductor_only_manual=True)
    assert filtered["conductor_only_manual"] is True
    assert filtered["conductor_counts"][origin] == 1
    if origin == "manual":
        assert filtered["write_count"] == 1
        chosen = filtered
    else:
        assert filtered["write_count"] == 0 and "confirmation_id" not in filtered
        assert filtered["conductor_counts"]["excluded"] == 1
        assert page(service, filtered, "left_out")["conductor"]["status"] == "excluded"
        chosen = report
    header = batches.TagEditorBatches(service)._header(chosen["confirmation_id"])
    assert header["conductor_only_manual"] is chosen["conductor_only_manual"]
    assert path.read_bytes() == original
    assert apply(service, chosen)["written"] == 1
    assert ID3(path)["TPE3"].text == ["Mira Dahl"]


def test_continue_rechecks_the_frozen_option_and_credit_before_writing(song):
    service, path, selection, save = song
    before = path.read_bytes()
    save()
    report = preview(service, **selection, conductor_only_manual=True)
    folder = path.parent
    away = folder.with_name("offline")
    folder.rename(away)
    try:
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": report["confirmation_id"]}
        )
        assert paused["status"] == "paused", paused.get("error")
    finally:
        away.rename(folder)
    with pytest.raises(ValueError):
        service.resume_operation_run(paused["run_id"], arguments={"conductor_only_manual": False})
    save(credited_name="M. Dahl")
    resumed = service.resume_operation_run(paused["run_id"])
    assert resumed["status"] == "completed"
    result = resumed["result"]
    assert result["written"] == 0 and result["left_out_count"] == 1
    assert path.read_bytes() == before


def test_missing_or_changed_position_proof_never_confirms_a_full_auto_song(tmp_path, monkeypatch):
    from tests.unit.application.test_conductor_approval import automatic_position
    from tests.unit.application.test_disc_titles import OTHER, cache_release, release

    seed = automatic_position(tmp_path, monkeypatch)
    before = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        for manual in (False, True):
            report = preview(service, whole_library=True, conductor_only_manual=manual)
            counts = report["conductor_counts"]
            assert counts["unproven"] == 1 and counts["conflict"] == 0
            assert counts["full_auto"] == counts["manual"] == counts["excluded"] == 0
            assert "confirmation_id" not in report
            row = page(service, report, "left_out")
            assert "Full Auto found the work, but not exactly this recording." in row["reason"]

        cache_release(service, release())
        ready = preview(service, whole_library=True)
        assert ready["conductor_counts"]["full_auto"] == 1
        assert page(service, ready, "changes")["conductor"]["proof"] == "position"
        changed = release()
        changed["media"][1]["tracks"][0]["recording"]["id"] = OTHER
        cache_release(service, changed)
        result = apply(service, ready)
        assert result["written"] == 0 and result["left_out_count"] == 1
        assert seed.source_path.read_bytes() == before


def test_unapproved_songs_count_as_missing_research_without_reading_local_credits(
    song, monkeypatch
):
    from mutagen.id3 import TPE3, TXXX
    from tests.unit.audio.test_release_fill_write import _song

    from beatneat.audio.synthetic_media import write_wma

    service, path, _, save = song
    save()
    monkeypatch.setattr(batches, "CHUNK_TRACKS", 2)
    root = path.parent
    present, conflict, missing = (root / f"extra-{i}.mp3" for i in range(3))
    for extra in (present, conflict, missing):
        _song(extra)
    for other, field in (
        (present, TPE3(encoding=3, text=["My credit"])),
        (conflict, TXXX(encoding=3, desc="CONDUCTOR", text=["My custom credit"])),
    ):
        tags = ID3(other)
        tags.add(field)
        tags.save(other)
    unsupported = write_wma(root / "extra.wma")
    service.scan(roots=[root])
    tracks = [
        {"inventory_id": service.get_inventory(p)["id"], "path": str(p)}
        for p in (missing, present, path, conflict, unsupported)
    ]
    report = preview(service, tracks=tracks)
    assert report["chunk_count"] == 3
    counts = report["conductor_counts"]
    assert counts["ready"] == counts["unsupported"] == 1
    assert counts["present"] == counts["conflict"] == 0
    assert counts["needs_research"] == report["needs_research_count"] == 3
    remaining = service.invoke(
        batches.TAG_BATCH_ITEMS,
        {"confirmation_id": report["confirmation_id"], "kind": "left_out", "offset": 1},
    )
    assert [row["conductor"]["status"] for row in remaining["items"]] == [
        "needs_research",
        "needs_research",
        "unsupported",
    ]
    for row in remaining["items"]:
        assert row["notes"]["conductor"] == row["conductor"]["reason"]


def test_changed_album_keeps_the_file_reason_alongside_the_conductor_conflict(song):
    from mutagen.id3 import TALB

    service, path, selection, save = song
    save()
    tags = ID3(path)
    tags.setall("TALB", [TALB(encoding=3, text=["Personal album"])])
    tags.save(path)
    service.scan(roots=[path.parent])
    report = preview(service, **selection)
    assert report["conductor_counts"]["conflict"] == 1 and not report["write_count"]
    assert page(service, report, "left_out")["notes"]["file"] == release_fill.ALBUM_CHANGED


def test_fill_can_add_both_the_approved_artist_list_and_the_conductor_in_one_patch(
    tmp_path, monkeypatch
):
    from tests.unit.application.test_song_artist_plan import IDS, NAMES, duet_seed
    from tests.unit.automation.test_song_artists_fill import _finish

    from beatneat.application.uat_seed import _RECORDING_ID
    from beatneat.audio.song_artists import read_song_artists

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        before = seed.source_path.read_bytes()
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session), _RECORDING_ID, now=datetime.now(UTC)
            )
        service.update_settings({"fill_missing_conductor": True})
        report = preview(service, whole_library=True)
        assert report["fields_changed"] == {"song_artists": 1, "conductor": 1}
        result = apply(service, report)
        assert result["written"] == 1
        artists = read_song_artists(seed.source_path)
        assert (artists.names, artists.artist_ids) == (NAMES, IDS)
        assert ID3(seed.source_path)["TPE3"].text == ["Mira Dahl"]
        service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
        assert seed.source_path.read_bytes() == before
