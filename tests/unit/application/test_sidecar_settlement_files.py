"""Untrusted file content is optional to display but never optional to verify."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, OTHER, conflict, settlements
from tests.unit.automation.test_artist_image_operations import _IMAGE
from tests.unit.automation.test_review_album_cover_recovery import OLD
from tests.unit.db.test_plex_music_nfo_migration import _plan

from beatneat.application.artist_image_transactions import (
    ArtistFolderImageTransactions,
    ArtistFolderPlan,
)
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
from beatneat.application.sidecar_settlements import SidecarSettlements
from beatneat.db.engine import create_database, create_session_factory


@pytest.mark.parametrize("family", ["artist_image", "plex_nfo"])
def test_local_artist_and_nfo_use_the_same_confirmed_runner(tmp_path, family):
    engine = create_database(tmp_path / "sidecars.sqlite")
    try:
        factory = create_session_factory(engine)
        album = _plan(tmp_path)
        if family == "artist_image":
            store = ArtistFolderImageTransactions(factory).store
            target = album.target.parent.parent / "artist-poster.jpg"
            earlier, current = OLD, CURRENT
        else:
            store = PlexNfoTransactions(factory).store
            target = album.target
            earlier, current = b"<album>earlier</album>", b"\xff\x00\xff"
        target.parent.mkdir(parents=True)
        target.write_bytes(earlier)
        before, _ = read_sidecar_file(target, maximum_bytes=10000)
        if family == "artist_image":
            plan = ArtistFolderPlan(
                album.owner,
                1,
                "3" * 64,
                target,
                album.library_root,
                album.backup_root,
                _IMAGE,
                "image/jpeg",
                2000,
                "c" * 64,
                before,
                True,
            )
        else:
            plan = replace(album, existing=before)
        event = store.preview(plan.target_key, plan.serialize())
        intent = store.advance(event, "INTENT_RECORDED")
        original = plan.backup_path(event.operation_id, "original")
        original.parent.mkdir(parents=True)
        original.write_bytes(earlier)
        target.write_bytes(current)
        store.advance(intent, "RECOVERY_REQUIRED")
        runner = SidecarSettlements(factory)
        preview = runner.preview(event.operation_id)
        assert preview.can_restore and preview.event.family == family
        settled = runner.execute(preview.event.operation_id, "restore")
        assert target.read_bytes() == earlier
        assert runner.undo(settled.operation_id).phase == "UNDONE"
        assert target.read_bytes() == current
        again = store.preview(plan.target_key, plan.serialize())
        assert store.advance(again, "INTENT_RECORDED")
    finally:
        engine.dispose()


@pytest.mark.parametrize("choice", ["keep", "restore"])
def test_damaged_picture_can_be_kept_or_put_back_exactly(tmp_path, monkeypatch, choice):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        damaged = b"broken picture"
        plan.target.write_bytes(damaged)
        runner = settlements(service)
        preview = runner.preview(op)
        assert preview.can_restore
        event = runner.execute(preview.event.operation_id, choice)
        if choice == "restore":
            assert plan.target.read_bytes() == OLD
            runner.undo(event.operation_id)
        assert plan.target.read_bytes() == damaged


@pytest.mark.parametrize(
    "problem, reason",
    [("second", "more than one"), ("name", "name"), ("size", "too large"), ("link", "link")],
)
def test_unsafe_or_ambiguous_sidecar_explains_the_refusal(tmp_path, monkeypatch, problem, reason):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        if problem == "second":
            (path.parent / "cover.jpg").write_bytes(OTHER)
        elif problem == "name":
            plan.target.rename(path.parent / "cover.jpg")
        elif problem == "size":
            with plan.target.open("r+b") as stream:
                stream.truncate(25_000_001)
        else:
            from beatneat.application import album_cover_plan
            from beatneat.application.metadata_mutation import (
                LINK_IN_PATH,
                MetadataMutationError,
            )

            original = album_cover_plan._assert_no_reparse_components

            def refuse_link(entry):
                if entry == plan.target:
                    raise MetadataMutationError("Untrusted link", kind=LINK_IN_PATH)
                original(entry)

            monkeypatch.setattr(album_cover_plan, "_assert_no_reparse_components", refuse_link)
        with pytest.raises(ValueError, match=reason):
            settlements(service).preview(op)
