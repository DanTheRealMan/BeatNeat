"""Apply must retire a previous artist's sort and another disc's title."""

import json
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_disc_titles import DISC, approve, cache_release, release
from tests.unit.application.test_sort_name_plan import ACT, GUEST, SORT, seed_sorts
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.audio.disc_titles import read_disc_title
from beatneat.audio.media import inspect_media
from beatneat.automation.browser_review.apply_preview import _changes
from beatneat.automation.service import AutomationService
from beatneat.providers.musicbrainz import MusicBrainzArtistIdentity, musicbrainz_web_service_base
from beatneat.providers.musicbrainz_tracklists import release_tracklist_cache_key
from beatneat.ui.review_items import apply_change_rows, managed_field_pairs
from beatneat.ui.review_removals import removed as removal_label

OPTIONS = {"fill_missing_disc_titles": True, "fill_missing_sort_names": True}
RELEASE = "99999999-4321-4321-8321-cba987654321"
NEXT = "The Feathers"
NEXT_SORT = "Feathers, The"
NEXT_DISC = "Afternoon takes"


def _second_proposal(
    service, path, monkeypatch, *, artist_id=GUEST, album="Second Album", release_id=RELEASE
):
    previous = uat_seed._SyntheticMusicBrainz.recording

    def recording(self, *args, **kwargs):
        song = previous(self, *args, **kwargs)
        artist = MusicBrainzArtistIdentity(artist_id, NEXT, NEXT, NEXT_SORT)
        credit = {"artist_credit": NEXT, "artist_identities": (artist,)}
        edition = replace(
            song.releases[0],
            release_id=release_id,
            title=album,
            release_group_title=album,
            **credit,
        )
        return replace(song, releases=(edition,), **credit)

    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", recording)
    service.scan(selected_files=[path])
    FingerprintService(
        service.session_factory, uat_seed._SyntheticFingerprintAdapter(path)
    ).fingerprint_file(path)
    found = IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(path)
    assert found.candidate_count == 1
    return SimpleNamespace(
        source_path=path, candidate_id=service._review_queue_item(path).top_candidate_id
    )


def _new_disc(service):
    page = release()
    page.update(id=RELEASE, title="Second Album")
    page["media"][1]["title"] = NEXT_DISC
    cache_release(
        service, page, key=release_tracklist_cache_key(musicbrainz_web_service_base(None), RELEASE)
    )


@pytest.mark.parametrize("fill", [True, False])
def test_change_after_fill_or_two_applies_replaces_only_proven_values(tmp_path, monkeypatch, fill):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        cache_release(service, release())
        if not fill:
            service.update_settings(OPTIONS)
        result = _confirm(service, seeded, _preview(service, seeded))
        path = Path(result["target_path"])
        proposal = _second_proposal(service, path, monkeypatch)
        if fill:
            service.update_settings(OPTIONS)
            assert apply(service, preview(service, whole_library=True))["written"] == 1
        original = path.read_bytes()
        tags = ID3(path, translate=False)
        assert tags["TSOP"].text == tags["TSO2"].text == [SORT]
        assert read_disc_title(tags, kind="id3") == DISC
        approve(service, proposal)
        locked = service.preview_review_apply(
            path, proposal.candidate_id, lock_artist=True, lock_album=True
        )
        assert not any(
            r.get("before") for r in locked.get("sort_names", []) + locked.get("disc_titles", [])
        )
        service.update_settings(dict.fromkeys(OPTIONS, False))
        off = _preview(service, proposal)
        assert "disc_titles" not in off and "sort_names" not in off
        service.update_settings(
            OPTIONS | {"full_auto_processing_enabled": True, "online_lookup_enabled": True}
        )
        _new_disc(service)
        plan = _preview(service, proposal)
        with pytest.raises(ValueError, match="changed since the preview"):
            _confirm(service, proposal, off)
        values = plan["manifest"]["managed_values"]
        assert (values["artist"], values["album_artist"]) == (NEXT, NEXT)
        assert values["album"] == "Second Album"
        assert [(r.get("before"), r.get("after")) for r in plan["sort_names"]] == [
            (SORT, NEXT_SORT),
            (SORT, NEXT_SORT),
        ]
        assert plan["disc_titles"][0]["before"] == DISC
        assert plan["disc_titles"][0]["after"] == NEXT_DISC
        dry_run = service.plan_full_auto([path])["items"][0]["fields"]["write"]
        assert dry_run["disc_title"] == {"current": DISC, "planned": NEXT_DISC}
        for field in ("artist_sort", "album_artist_sort"):
            assert dry_run[field] == {"current": SORT, "planned": NEXT_SORT}
        manifest = deserialize_mutation_manifest(
            json.dumps(plan["confirmation_manifests"][0], sort_keys=True, separators=(",", ":"))
        )
        pairs = managed_field_pairs(inspect_media(path).metadata, manifest)
        for label, old, new in (
            ("Artist sort", SORT, NEXT_SORT),
            ("Album artist sort", SORT, NEXT_SORT),
            ("Disc 2 title", DISC, NEXT_DISC),
        ):
            assert (label, old, new) in pairs
            assert {"field": label, "before": old, "after": new} in _changes(manifest)
        assert path.read_bytes() == original
        receipt = _confirm(service, proposal, plan)
        saved = ID3(Path(receipt["target_path"]), translate=False)
        assert saved["TSOP"].text == saved["TSO2"].text == [NEXT_SORT]
        assert read_disc_title(saved, kind="id3") == NEXT_DISC
        assert preview(service, whole_library=True)["write_count"] == 0
        service.undo_review_apply(receipt["operation_id"])
        assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("changes", "removed"),
    [
        ({"artist": NEXT, "lock_album_artist": True}, {"Artist sort"}),
        ({"album_artist": NEXT, "artist": "The Alders"}, {"Album artist sort"}),
        ({"album": "Summer Songs"}, {"Disc title"}),
        ({"album": "Summer Songs", "disc_number": 2, "disc_total": 2}, {"Disc 2 title"}),
        ({"disc_number": 1, "disc_total": 2}, {"Disc 1 title"}),
    ],
)
def test_manual_apply_clears_only_the_changed_role_or_disc(tmp_path, monkeypatch, changes, removed):
    from beatneat.application.activity_feed import field_changes
    from beatneat.db.activity_repository import ActivityRepository

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS)
        approve(service, seeded)
        cache_release(service, release())
        path = Path(_confirm(service, seeded, _preview(service, seeded))["target_path"])
        tags = ID3(path, translate=False)
        tags["TSOP"].text = ["My filing order"]
        tags.save(path, v2_version=tags.version[1])
        service.scan(selected_files=[path])
        original = path.read_bytes()
        changed = service.approve_values(path, evidence_note="Synthetic edit.", **changes)
        proposal = SimpleNamespace(source_path=path, candidate_id=changed["candidate_id"])
        plan = _preview(service, proposal)
        manifest = deserialize_mutation_manifest(
            json.dumps(plan["confirmation_manifests"][0], sort_keys=True, separators=(",", ":"))
        )
        rows = apply_change_rows(path.name, inspect_media(path).metadata, manifest)
        labels = {
            "Artist sort": ("artist_sort", "My filing order"),
            "Album artist sort": ("album_artist_sort", SORT),
            "Disc title": ("disc_title", DISC),
            "Disc 1 title": ("disc_title", DISC),
            "Disc 2 title": ("disc_title", DISC),
        }
        assert {
            row.field for row in rows if row.field in labels and row.after == removal_label()
        } == removed
        for label in removed:
            assert {"field": label, "before": labels[label][1], "after": None} in _changes(manifest)
        receipt = _confirm(service, proposal, plan)
        saved = ID3(Path(receipt["target_path"]), translate=False)
        assert ("TSOP" in saved) == ("Artist sort" not in removed)
        assert ("TSO2" in saved) == ("Album artist sort" not in removed)
        assert read_disc_title(saved, kind="id3") == (
            None if "disc_title" in {labels[field][0] for field in removed} else DISC
        )
        operation = receipt["operation_id"]
        with service.session_factory() as session:
            payload = ActivityRepository(session).prepared_payloads([operation])[operation]
        for label in removed:
            field, before = labels[label]
            assert (field, before, None) in [
                (item.field, item.before, item.after) for item in field_changes(payload)
            ]
        service.undo_review_apply(operation)
        assert path.read_bytes() == original


def test_spelling_id_and_new_names_already_in_sort_order_are_protected():
    from beatneat.domain.sort_names import sort_belongs_to_old_artist

    for old, new, existing, before_ids, after_ids in (
        ("Bjork", "Björk", "My order", (), ()),
        ("Beatles", "The Beatles", "My order", (), ()),
        ("The Alders", "The Feathers", "My order", (GUEST,), (GUEST,)),
        ("The Alders", "The Feathers", "Feathers, The", (), (GUEST,)),
        ("The Alders", "Jane Finch", "Finch, Jane", (), ()),
    ):
        assert not sort_belongs_to_old_artist(old, new, existing, before_ids, after_ids)
    assert sort_belongs_to_old_artist("The Alders", NEXT, "Personal order", (), (GUEST,))
    assert sort_belongs_to_old_artist("The Alders", NEXT, SORT, (), ())


def test_a_carried_id_is_not_proof_that_a_new_credit_has_the_same_artist(tmp_path, monkeypatch):
    from beatneat.application.sort_names import plan_sort_names
    from beatneat.domain.release_identity import MusicBrainzTags

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS)
        approve(service, seeded)
        path = Path(_confirm(service, seeded, _preview(service, seeded))["target_path"])
        service.scan(selected_files=[path])
        changed = service.approve_values(
            path, artist=NEXT, album_artist=NEXT, evidence_note="No saved artist IDs."
        )
        with service.session_factory() as session:
            for tags, fields in (
                (None, {"artist_sort", "album_artist_sort"}),
                (MusicBrainzTags(album_id=(RELEASE,)), {"artist_sort", "album_artist_sort"}),
                (MusicBrainzTags(artist_ids=(ACT,)), {"album_artist_sort"}),
                (MusicBrainzTags(album_artist_ids=(ACT,)), {"artist_sort"}),
            ):
                plan = plan_sort_names(
                    session,
                    changed["candidate_id"],
                    path,
                    artist=NEXT,
                    album_artist=NEXT,
                    album="Second Album",
                    musicbrainz=tags,
                )
                assert plan.changes() == {
                    field: {"current": SORT, "planned": None} for field in fields
                }


@pytest.mark.parametrize("old", ["two", "legacy", "ape"])
def test_uncertain_slots_are_named_and_kept_on_a_change(tmp_path, monkeypatch, old):
    from mutagen.apev2 import APEv2
    from mutagen.id3 import TXXX

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS)
        approve(service, seeded)
        cache_release(service, release())
        path = Path(_confirm(service, seeded, _preview(service, seeded))["target_path"])
        if old == "ape":
            extra = APEv2()
            extra["ArtistSort"] = "Personal spelling"
            extra["DiscSubtitle"] = "Personal title"
            extra.save(path)
        else:
            tags = ID3(path, translate=False)
            if old == "legacy":
                del tags["TSOP"]
                del tags["TXXX:DISCSUBTITLE"]
            tags.add(TXXX(encoding=1, desc="Artist Sort", text=["Personal spelling"]))
            tags.add(TXXX(encoding=1, desc="Disc Title", text=["Personal title"]))
            tags.save(path, v2_version=tags.version[1])
        proposal = _second_proposal(service, path, monkeypatch)
        approve(service, proposal)
        _new_disc(service)
        plan = _preview(service, proposal)
        assert "kept" in plan["disc_titles"][0]["reason"]
        assert "kept" in plan["sort_names"][0]["reason"]
        assert plan["sort_names"][1]["after"] == NEXT_SORT
        saved = Path(_confirm(service, proposal, plan)["target_path"])
        if old == "ape":
            assert str(APEv2(saved)["ArtistSort"]) == "Personal spelling"
            assert str(APEv2(saved)["DiscSubtitle"]) == "Personal title"
        else:
            assert ID3(saved)["TXXX:Artist Sort"].text == ["Personal spelling"]
            assert ID3(saved)["TXXX:Disc Title"].text == ["Personal title"]
        assert ID3(saved)["TSO2"].text == [NEXT_SORT]


def test_fill_after_an_album_change_fills_only_the_newly_empty_slot(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS)
        approve(service, seeded)
        cache_release(service, release())
        path = Path(_confirm(service, seeded, _preview(service, seeded))["target_path"])
        proposal = _second_proposal(service, path, monkeypatch)
        approve(service, proposal)
        plan = _preview(service, proposal)
        assert plan["disc_titles"][0]["status"] == "cleared"
        changed = Path(_confirm(service, proposal, plan)["target_path"])
        assert read_disc_title(ID3(changed, translate=False), kind="id3") is None
        _new_disc(service)
        fill = preview(service, whole_library=True)
        assert fill["fields_changed"] == {"disc_title": 1}
        assert apply(service, fill)["written"] == 1
        assert read_disc_title(ID3(changed, translate=False), kind="id3") == NEXT_DISC


@pytest.mark.parametrize("same", ["artist_id", "album_spelling", "release_id"])
def test_unchanged_identity_protects_its_own_fields_only(tmp_path, monkeypatch, same):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS)
        approve(service, seeded)
        cache_release(service, release())
        path = Path(_confirm(service, seeded, _preview(service, seeded))["target_path"])
        proposal = _second_proposal(
            service,
            path,
            monkeypatch,
            artist_id=ACT if same == "artist_id" else GUEST,
            album="The Synthetic Vérified Album" if same == "album_spelling" else "Second Album",
            release_id=uat_seed._RELEASE_ID if same == "release_id" else RELEASE,
        )
        approve(service, proposal)
        _new_disc(service)
        plan = _preview(service, proposal)
        saved = ID3(Path(_confirm(service, proposal, plan)["target_path"]), translate=False)
        assert (
            saved["TSOP"].text == saved["TSO2"].text == [SORT if same == "artist_id" else NEXT_SORT]
        )
        assert read_disc_title(saved, kind="id3") == (NEXT_DISC if same == "artist_id" else DISC)


@pytest.mark.parametrize("case", ["artist", "album_artist", "disc", "replace"])
def test_history_only_keeps_an_original_when_old_release_fields_go(tmp_path, monkeypatch, case):
    from beatneat.application.backup_policy import review_backup_note
    from beatneat.ui.review_items import apply_backup_count

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(OPTIONS | {"backup_strategy": "database_history"})
        approve(service, seeded)
        cache_release(service, release())
        adding = _preview(service, seeded)
        assert not adding["backup_retained"]
        path = Path(_confirm(service, seeded, adding)["target_path"])
        original = path.read_bytes()
        if case == "replace":
            proposal = _second_proposal(service, path, monkeypatch)
            approve(service, proposal)
            _new_disc(service)
        else:
            values = {
                "artist": {"artist": NEXT, "lock_album_artist": True},
                "album_artist": {"album_artist": NEXT, "artist": "The Alders"},
                "disc": {"disc_number": 1, "disc_total": 2},
            }[case]
            edit = service.approve_values(path, evidence_note="Synthetic edit.", **values)
            proposal = SimpleNamespace(source_path=path, candidate_id=edit["candidate_id"])
        plan = _preview(service, proposal)
        assert plan["backup_retained"] and "Undo is possible" in plan["backup_note"]
        mixed = [
            deserialize_mutation_manifest(
                json.dumps(
                    entry["confirmation_manifests"][0], sort_keys=True, separators=(",", ":")
                )
            )
            for entry in (adding, plan)
        ]
        assert apply_backup_count(mixed, False) == 1
        note = review_backup_note(mixed, retained=False)
        assert "The originals are kept" in note
        assert note.endswith("For the other songs BeatNeat keeps the old tags.")
        assert plan["recovery_capacity"]["planned_file_count"] == 1
        receipt = _confirm(service, proposal, plan)
        assert receipt["backup_retained"] and Path(receipt["backup_path"]).read_bytes() == original
        service.undo_review_apply(receipt["operation_id"])
        assert path.read_bytes() == original
