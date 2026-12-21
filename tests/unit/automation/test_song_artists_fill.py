"""A finished duet can gain a separate list, but Fill cannot change its identities."""

from contextlib import closing
from dataclasses import replace

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_song_artist_plan import DUET, IDS, NAMES, duet_seed
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.audio.song_artists import read_song_artists
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService


def _finish(service, seed):
    service.update_settings({"featured_artist_policy": "include_featured"})
    service.approve(seed.source_path, seed.candidate_id)
    _confirm(service, seed, _preview(service, seed))
    assert not read_song_artists(seed.source_path).names
    assert read_song_artists(seed.source_path).artist_ids == IDS
    service.update_settings({"fill_missing_song_artists": True})


@pytest.mark.parametrize("field", ["artist", "album", "title"])
def test_fill_respects_a_previous_keep_choice_even_if_the_words_match(tmp_path, monkeypatch, field):
    import json

    from sqlalchemy import select

    from beatneat.application.song_artists import finished_song_artists
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(seed.source_path)
            decision = session.scalar(select(ReviewDecisionModel))
            session.expunge(decision)
            decision.review_choices_json = json.dumps({"keep": [field], "date": None})
            result = finished_song_artists(session, record, decision)
            assert result.values == (NAMES if field == "title" else ())
            if field == "artist":
                assert result.reason == "You kept the artist, so the list stays as it is."


def test_later_research_can_complete_a_missing_list_but_never_reverse_it(tmp_path, monkeypatch):
    from sqlalchemy import select
    from tests.unit.application.test_finished_sort_names import _save_run

    from beatneat.application import song_artists, uat_seed
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        FingerprintService(
            service.session_factory, uat_seed._SyntheticFingerprintAdapter(seed.source_path)
        ).fingerprint_file(seed.source_path)
        original = song_artists.saved_credits
        evidence = {}

        def incomplete(*args, **kwargs):
            for primary, payload in original(*args, **kwargs):
                if primary:
                    evidence.update(payload)
                    payload.pop("artist_identities")
                yield primary, payload

        monkeypatch.setattr(song_artists, "saved_credits", incomplete)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(seed.source_path)
            decision = session.scalar(select(ReviewDecisionModel))

            def plan():
                return song_artists.finished_song_artists(session, record, decision)

            assert plan().status == "needs_research"
            _save_run(session, record, evidence)
            assert plan().values == NAMES
            for person, artist_id in zip(evidence["artist_identities"], reversed(IDS), strict=True):
                person["artist_id"] = artist_id
            _save_run(session, record, evidence, days=2)
            assert not plan().values
            assert plan().reason == "The credit changed since your approval."


def test_primary_only_guest_does_not_request_research_again(tmp_path, monkeypatch):
    from tests.unit.automation.test_sort_guest_changes import MAIN, SORT, _seed

    seed = _seed(tmp_path, monkeypatch, "mp3", old=MAIN, order=SORT, guest=True)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        _confirm(service, seed, _preview(service, seed))
        tags = ID3(seed.source_path)
        tags.delall("TSOP")
        tags.save(seed.source_path, v2_version=4)
        service.scan(roots=[seed.source_path.parent])
        service.update_settings(
            {"fill_missing_song_artists": True, "fill_missing_sort_names": True}
        )
        plan = preview(service, whole_library=True)
        assert plan["needs_research_count"] == 0, plan
        assert plan["write_count"] == 0 and "confirmation_id" not in plan
        (item,) = service.invoke(
            batches.TAG_BATCH_ITEMS, {"confirmation_id": plan["preview_id"], "kind": "unchanged"}
        )["items"]
        assert item["song_artists"]["reason"] == "The guest is in the title, by your setting."
        assert item["notes"]["artist_sort"] == item["song_artists"]["reason"]


def test_missing_id_on_one_credited_guest_is_a_permanent_skip(tmp_path, monkeypatch):
    from sqlalchemy import select

    from beatneat.application import song_artists
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        original = song_artists.saved_credits

        def without_guest_id(*args, **kwargs):
            for primary, payload in original(*args, **kwargs):
                payload["artist_identities"][-1]["artist_id"] = None
                yield primary, payload

        monkeypatch.setattr(song_artists, "saved_credits", without_guest_id)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(seed.source_path)
            decision = session.scalar(select(ReviewDecisionModel))
            artist = song_artists.finished_song_artists(session, record, decision)
            assert artist.reason == "MusicBrainz has no ID for one of the artists."
            assert not artist.values and artist.status != "needs_research"


def test_completed_sort_credits_distinguish_guests_and_missing_ids():
    from beatneat.application.sort_names import _role

    credit = {
        "artist_credit": DUET,
        "artist_identities": [
            {"artist_id": i, "credited_name": n} for i, n in zip(IDS, NAMES, strict=True)
        ],
    }
    assert (
        _role(credit, NAMES[0], IDS[:1], ()).reason == "The guest is in the title, by your setting."
    )
    credit["artist_identities"][1]["artist_id"] = None
    assert _role(credit, DUET, IDS, ()).reason == "MusicBrainz has no ID for one of the artists."
    assert _role({}, DUET, IDS, ()).status == "needs_research"


@pytest.mark.parametrize("retained", [True, False])
def test_fill_only_adds_the_list_and_respects_the_original_backup_choice(
    tmp_path, monkeypatch, retained
):
    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        before = path.read_bytes()
        if not retained:
            service.update_settings({"backup_strategy": "database_history"})
        chosen = [{"inventory_id": service.get_inventory(path)["id"], "path": str(path)}]
        plan = preview(service, tracks=chosen)
        assert plan["fields_changed"] == {"song_artists": 1}
        assert plan["backup_retained"] is retained
        (item,) = service.invoke(
            batches.TAG_BATCH_ITEMS, {"confirmation_id": plan["confirmation_id"]}
        )["items"]
        assert item["song_artists"]["artist_ids"] == list(IDS)
        assert item["song_artists"]["display"] == DUET
        assert item["changes"] == [{"field": "song_artists", "before": [], "after": list(NAMES)}]
        assert path.read_bytes() == before
        result = apply(service, plan)
        assert result["written"] == 1, result
        after = read_song_artists(path)
        assert (after.names, after.artist_ids, after.display) == (NAMES, IDS, DUET)
        tags = ID3(path, translate=False)
        assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(NAMES)
        assert preview(service, whole_library=True)["write_count"] == 0
        if retained:
            service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
            assert path.read_bytes() == before
        else:
            assert result["undo_operation"] is None


def test_confirmation_rechecks_even_a_change_to_ids_that_keeps_the_same_names(
    tmp_path, monkeypatch
):
    from beatneat.application import song_artists

    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        before = path.read_bytes()
        plan = preview(service, whole_library=True)
        current = song_artists.finished_song_artists

        def reordered(*args, **kwargs):
            return replace(current(*args, **kwargs), artist_ids=IDS[::-1])

        monkeypatch.setattr(song_artists, "finished_song_artists", reordered)
        result = apply(service, plan)
        assert result["written"] == 0 and result["left_out_count"] == 1
        assert path.read_bytes() == before


@pytest.mark.parametrize("ids", [[], list(IDS[::-1]), [IDS[0], IDS[0], IDS[1]]])
def test_fill_neither_repairs_nor_normalizes_missing_or_mismatched_ids(tmp_path, monkeypatch, ids):
    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        tags = ID3(path)
        key = "TXXX:MusicBrainz Artist Id"
        if ids:
            tags[key].text = ids
        else:
            del tags[key]
        tags.save(path, v2_version=4)
        service.scan(roots=[path.parent])
        before = path.read_bytes()
        plan = preview(service, whole_library=True)
        assert plan["write_count"] == 0
        assert path.read_bytes() == before
