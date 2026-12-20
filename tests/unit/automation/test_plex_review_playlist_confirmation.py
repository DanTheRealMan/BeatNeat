"""Review playlist confirmations bind the chosen tracks and their selection inputs."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from tests.unit.automation import test_plex_playlist_recipes as _playlist_tests

from beatneat.automation import plex_playlist_recipes
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel, ScanRootModel
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.pipeline import ReviewState

playlist_fixture = _playlist_tests.playlist_fixture


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        ("heartbeat", False),
        ("unrelated", False),
        ("display_setting", True),
        ("new_match", False),
        ("review_state", True),
        ("candidate", True),
        ("candidate_status", True),
        ("path", True),
        ("availability", True),
        ("order_value", True),
        ("settings", True),
        ("roots", True),
    ],
)
def test_review_playlist_confirmation_checks_its_selection_and_saved_settings(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch, change: str, refused: bool
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    selected, other = ids
    ops = PlexPlaylistRecipes(service)
    lease = WriterLease(service.engine, kind="api-server")
    assert lease.acquire()
    try:
        if change == "new_match":
            # The second track already has a proposal but is outside the readable inventory.
            with service.session_factory.begin() as session:
                session.add(
                    IdentificationCandidateModel(
                        id=str(uuid4()),
                        inventory_record_id=other,
                        provider="synthetic",
                        title="A second proposal",
                        artist="Artist",
                        confidence_score=0.80,
                        rank=1,
                        status="proposed",
                        query_summary="Synthetic proposal",
                        retrieved_at=datetime.now(UTC),
                    )
                )
                track = session.get(InventoryRecordModel, other)
                assert track is not None
                track.status = "unavailable"
                track.review_state = ReviewState.REQUIRED.value

        recipe = {
            "name": "A Review playlist",
            "rule": {"source_filter": {"source": "review", "state": "all"}},
            "sort": {"field": "date"},
        }
        recipe_id = ops.save(recipe)["recipe_id"]
        preview = ops.preview(recipe_id)
        assert preview["status"] == "ready"
        assert [row["id"] for row in preview["after"]] == [selected]
        read_selection = plex_playlist_recipes.select_playlist_tracks

        def select_then_change(*args, **kwargs):
            selection = read_selection(*args, **kwargs)
            assert [track.id for track in selection.tracks] == [selected]
            if change == "heartbeat":
                assert lease.renew()
                return selection
            with service.session_factory.begin() as session:
                target = other if change in {"unrelated", "new_match"} else selected
                track = session.get(InventoryRecordModel, target)
                assert track is not None
                if change == "unrelated":
                    track.title = "A change outside the selection"
                elif change == "new_match":
                    track.status = "ok"
                elif change == "review_state":
                    track.review_state = ReviewState.REJECTED.value
                elif change == "candidate":
                    previous = session.scalar(
                        select(IdentificationCandidateModel).where(
                            IdentificationCandidateModel.inventory_record_id == selected
                        )
                    )
                    assert previous is not None
                    previous.confidence_score = 0.5
                    session.add(
                        IdentificationCandidateModel(
                            id=str(uuid4()),
                            inventory_record_id=selected,
                            identification_run_id=previous.identification_run_id,
                            provider="synthetic",
                            title="A new top proposal",
                            artist="Artist",
                            confidence_score=1,
                            release_confidence_score=1,
                            rank=previous.rank,
                            status=previous.status,
                            query_summary="Synthetic proposal",
                            retrieved_at=datetime.now(UTC),
                        )
                    )
                elif change == "candidate_status":
                    session.execute(
                        update(IdentificationCandidateModel)
                        .where(IdentificationCandidateModel.inventory_record_id == selected)
                        .values(status="rejected")
                    )
                elif change == "path":
                    track.path = str(Path(track.path).with_name("Moved track.mp3"))
                elif change == "availability":
                    track.status = "unavailable"
                elif change == "order_value":
                    track.date = "2020"
                elif change in {"settings", "display_setting"}:
                    repository = UserSettingsRepository(session)
                    edited = (
                        {"research_confidence_routing": "calibrated"}
                        if change == "settings"
                        else {"theme": "midnight"}
                    )
                    repository.save(repository.read().model_copy(update=edited))
                elif change == "roots":
                    root = session.scalar(select(ScanRootModel))
                    assert root is not None
                    root.available = False
            return selection

        with monkeypatch.context() as execution:
            execution.setattr(plex_playlist_recipes, "select_playlist_tracks", select_then_change)
            if refused:
                with pytest.raises(ValueError, match="The playlist preview is stale"):
                    ops.execute(recipe_id, preview["confirmation_id"])
                assert not plex.lists
                return

            applied = ops.execute(recipe_id, preview["confirmation_id"])

        assert applied["status"] == "applied"
        assert [row.rating_key for row in plex.list_playlist_items(applied["playlist_key"])] == [
            row["rating_key"] for row in preview["after"]
        ]
        if change == "new_match":
            following = ops.preview(recipe_id)
            assert following["status"] == "ready"
            assert {row["id"] for row in following["after"]} == {selected, other}
    finally:
        lease.release()


def test_review_playlist_checks_for_changes_during_plex_planning(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save(
        {
            "name": "A Review playlist",
            "rule": {"source_filter": {"source": "review", "state": "all"}},
        }
    )["recipe_id"]
    preview = ops.preview(recipe_id)
    get_playlists = plex.list_static_audio_playlists

    def change_while_planning():
        with service.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == ids[0])
                .values(status="unavailable")
            )
        return get_playlists()

    with monkeypatch.context() as planning:
        planning.setattr(plex, "list_static_audio_playlists", change_while_planning)
        with pytest.raises(ValueError, match="The playlist preview is stale"):
            ops.execute(recipe_id, preview["confirmation_id"])
    assert not plex.lists

    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(status="ok")
        )
    # A refusal must leave the issued confirmation available for the same exact plan.
    assert ops.execute(recipe_id, preview["confirmation_id"])["status"] == "applied"
