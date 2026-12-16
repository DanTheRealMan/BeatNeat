"""Verify the saved settings bound to a Review playlist selection."""

from __future__ import annotations

import pytest
from sqlalchemy import select, update
from tests.unit.automation import test_plex_playlist_recipes as _playlist_tests

from beatneat.application import playlist_review_scope as scope_module
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.playlist_source_filters import PlaylistReviewScope

playlist_fixture = _playlist_tests.playlist_fixture


def test_the_review_snapshot_compares_the_entire_saved_settings_document(playlist_fixture) -> None:
    service, _plex, _, _ids, _root = playlist_fixture
    with service.session_factory() as session:
        captured, _roots = scope_module.playlist_review_inputs(session)
        assert captured == UserSettingsRepository(session).read().model_dump()


def test_a_setting_changed_during_the_selection_is_noticed(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A title policy saved during selection invalidates the earlier snapshot."""

    service, plex, _, ids, _root = playlist_fixture
    long_title = "Night Harbor " + "and the very long evening " * 5
    with service.session_factory.begin() as session:
        first = session.scalar(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.inventory_record_id == ids[0]
            )
        )
        assert first is not None
        first.status, first.title = "selected", long_title
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(review_state="approved")
        )
        repository = UserSettingsRepository(session)
        repository.save(
            repository.read().model_copy(
                update={"path_update_mode": "standardized", "naming_template": "{title}.mp3"}
            )
        )
    scope = PlaylistReviewScope(state="all", facets=("change:title",))

    def rows() -> set[int]:
        with service.session_factory() as session:
            return scope_module.playlist_review_track_ids(session, scope)

    assert ids[0] in rows()
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save(
        {"name": "Evening", "rule": {"source_filter": scope.model_dump(mode="json")}}
    )["recipe_id"]
    preview = ops.preview(recipe_id)
    read, snapshots = plex_playlist_recipes.select_playlist_tracks, []

    def change_after(session, *args, **kwargs):
        snapshots.append(session.connection().connection.driver_connection.in_transaction)
        selection = read(session, *args, **kwargs)
        with service.session_factory.begin() as writer:
            repository = UserSettingsRepository(writer)
            repository.save(
                repository.read().model_copy(update={"field_policy_title": "never_change"})
            )
        return selection

    with monkeypatch.context() as patched:
        patched.setattr(plex_playlist_recipes, "select_playlist_tracks", change_after)
        with pytest.raises(ValueError, match="The playlist preview is stale"):
            ops.execute(recipe_id, preview["confirmation_id"])

    assert snapshots == [True]
    assert ids[0] not in rows()
    assert not plex.lists
