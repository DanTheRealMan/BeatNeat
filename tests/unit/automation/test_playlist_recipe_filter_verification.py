"""Independent review probes for the 0.8.65 Plex playlists tool (expected to fail at 14154bbac).

Each test states what a fix must guarantee. Synthetic data and the existing Plex fake only.
"""

from __future__ import annotations

import json
import threading
import unicodedata

import pytest
from sqlalchemy import text, update
from tests.unit.automation import test_plex_playlist_recipes as _released_recipe_tests

from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput

# The synthetic library and Plex fake of the part's own recipe tests.
playlist_fixture = _released_recipe_tests.playlist_fixture

# A Review "Skipped" view captured as playlist rules. These ten ids are one of many small sets
# whose frozenset iteration order changes after a JSON round trip.
_SKIPPED = [262235, 133464, 3743, 141950, 112563, 215430, 12997, 166902, 238563, 137983]


def _skipped_review_recipe() -> dict[str, object]:
    return {
        "name": "Skipped picks",
        "rule": {
            "source_filter": {"source": "review", "state": "skipped", "skipped_ids": _SKIPPED}
        },
    }


def test_a_saved_review_scope_recipe_reserializes_byte_for_byte(playlist_fixture) -> None:
    """consume_preview, delete_confirmed and bind_if_current compare the stored document with
    the reloaded recipe's model_dump_json(). A fix must make every saved recipe re-serialize
    exactly (for example, keep skipped ids sorted)."""

    service, _plex, _, _ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    saved = ops.save(_skipped_review_recipe())
    reloaded = ops.recipes.get(saved["recipe_id"])
    confirmation = "a" * 32 + "." + "b" * 64
    ops.recipes.issue_preview(saved["recipe_id"], confirmation)
    assert ops.recipes.consume_preview(reloaded, confirmation), (
        "An issued preview of a saved Review-scope recipe can never be consumed: execute "
        "reports 'replaced, consumed or expired'."
    )


def test_a_review_scope_recipe_can_be_deleted_after_its_deletion_preview(
    playlist_fixture,
) -> None:
    """The owner must be able to delete any recipe the tool let them save."""

    service, plex, _, _ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    saved = ops.save(_skipped_review_recipe())
    preview = ops.preview_delete(saved["recipe_id"])
    assert ops.delete(saved["recipe_id"], preview["confirmation_id"])["status"] == "deleted"
    assert plex.lists == {}


def test_an_oversized_imported_filter_is_not_reported_as_a_taken_name(playlist_fixture) -> None:
    """A recipe document is limited to 32,768 characters by the table's CHECK. An imported
    Review filter with a few thousand skipped rows passes validation but fails that CHECK, and
    the IntegrityError is reported as a name clash. A fix must refuse it with the real reason
    (before saving), and never claim the name is taken."""

    service, _plex, _, _ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    big = {
        "name": "A unique synthetic name",
        "rule": {
            "source_filter": {
                "source": "review",
                "state": "skipped",
                "skipped_ids": list(range(150_000, 155_000)),
            }
        },
    }
    with pytest.raises(ValueError) as refused:
        ops.save(big)
    assert "already uses that name" not in str(refused.value)


def test_release_date_at_most_a_year_includes_that_years_full_dates(playlist_fixture) -> None:
    """Release dates are partial ("1999" or "1999-05-01"). "Release date at most 1999" compares
    text, so 1999-05-01 > "1999" and the track is left out. A fix must compare dates by their
    precision (a year bound covers the whole year) for at least / at most / is."""

    service, _plex, _, ids, root = playlist_fixture
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(date="1999-05-01")
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[1])
            .values(date="2004")
        )
    recipe = PlaylistRecipeInput.model_validate(
        {
            "name": "Older releases",
            "rule": {"metadata": [{"field": "date", "operator": "at_most", "value": "1999"}]},
        }
    )
    with service.session_factory() as session:
        found = [track.id for track in select_playlist_tracks(session, recipe, root).tracks]
    assert found == [ids[0]]


def test_text_rules_match_composed_and_decomposed_accents_alike(playlist_fixture) -> None:
    """Tags may hold decomposed accents (e + combining acute). The rule's text key only
    casefolds, so "Artist is Zoé Lane" misses a track tagged with the decomposed form. A fix
    must normalize both sides the same way (NFC or NFKC, then casefold)."""

    service, _plex, _, ids, root = playlist_fixture
    decomposed = unicodedata.normalize("NFD", "Zoé Lane")
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(artist=decomposed)
        )
    recipe = PlaylistRecipeInput.model_validate(
        {
            "name": "Accents",
            "rule": {"metadata": [{"field": "artist", "value": "Zoé Lane"}]},
        }
    )
    with service.session_factory() as session:
        found = [track.id for track in select_playlist_tracks(session, recipe, root).tracks]
    assert found == [ids[0]]


def _visible_review_scope(service, *, skipped: bool = False) -> dict[str, object]:
    from beatneat.db.review_repository import IdentificationReviewRepository

    with service.session_factory() as session:
        row = IdentificationReviewRepository(session).list_full_queue(processes=1)[0]
    if skipped:
        return {
            "source": "review",
            "state": "skipped",
            "skipped_ids": [*_SKIPPED, row.inventory_record_id],
        }
    return {"source": "review", "state": "all", "terms": [row.current_title.casefold()]}


@pytest.mark.parametrize(
    "kind", ["fixed", "rules", "library", "review", "skipped", "legacy_skipped", "legacy_delete"]
)
def test_saved_filter_shapes_round_trip_apply_and_delete(playlist_fixture, kind: str) -> None:
    service, plex, _, ids, _root = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    name = "Round trip " + kind
    if kind == "fixed":
        draft = {"name": name, "track_ids": list(reversed(ids))}
    elif kind == "rules":
        draft = {
            "name": name,
            "rule": {"metadata": [{"field": "filename", "operator": "contains", "value": "track"}]},
        }
    else:
        scope = (
            {"source": "library", "filter": {"formats": ["mp3"], "text": "Other track"}}
            if kind == "library"
            else _visible_review_scope(
                service, skipped=kind == "skipped" or kind.startswith("legacy")
            )
        )
        draft = {"name": name, "rule": {"source_filter": scope}}
    recipe_id = ops.save(draft)["recipe_id"]
    first = ops.recipes.get(recipe_id)
    assert first.stored_document == first.data.model_dump_json()
    if kind.startswith("legacy"):
        old = json.loads(first.stored_document)
        old["rule"]["source_filter"]["skipped_ids"].reverse()
        legacy = json.dumps(old, ensure_ascii=False, separators=(",", ":"))
        assert legacy != first.stored_document
        with service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE plex_playlist_recipes SET recipe_document = :doc WHERE recipe_id = :id"
                ),
                {"doc": legacy, "id": recipe_id},
            )
    else:
        ops.recipes.save(first.data, recipe_id)
        assert ops.recipes.get(recipe_id).stored_document == first.stored_document
    if kind == "legacy_delete":
        deletion = ops.preview_delete(recipe_id)
        assert ops.delete(recipe_id, deletion["confirmation_id"])["status"] == "deleted"
        assert not plex.lists
        return
    preview = ops.preview(recipe_id)
    assert preview["status"] == "ready"
    applied = ops.execute(recipe_id, preview["confirmation_id"])
    assert applied["status"] == "applied" and applied["recipe_bound"]
    assert [row.rating_key for row in plex.list_playlist_items(applied["playlist_key"])] == [
        row["rating_key"] for row in preview["after"]
    ]
    deletion = ops.preview_delete(recipe_id)
    assert ops.delete(recipe_id, deletion["confirmation_id"])["status"] == "deleted"
    assert applied["playlist_key"] in plex.lists


def test_turkish_dotted_capital_i_matches_its_decomposed_form(playlist_fixture) -> None:
    service, _, _, ids, root = playlist_fixture
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(artist="I\N{COMBINING DOT ABOVE}s\N{COMBINING CEDILLA}ik")
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[1])
            .values(artist="I\N{LATIN SMALL LETTER S WITH CEDILLA}ik")
        )
    recipe = PlaylistRecipeInput.model_validate(
        {
            "name": "City",
            "rule": {
                "metadata": [
                    {
                        "field": "artist",
                        "value": "\u0130\u015fik",
                    }
                ]
            },
        }
    )
    with service.session_factory() as session:
        selected = select_playlist_tracks(session, recipe, root)
    assert [row.id for row in selected.tracks] == [ids[0]]


@pytest.mark.parametrize("change_during_read", [False, True])
def test_review_scope_does_not_plan_under_the_playlist_lock(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch, change_during_read: bool
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save(
        {
            "name": "Review selection",
            "rule": {"source_filter": _visible_review_scope(service)},
        }
    )["recipe_id"]
    preview = ops.preview(recipe_id)
    lock = threading.Lock()
    real_select = plex_playlist_recipes.select_playlist_tracks
    calls = []

    def select_before_lock(*args, **kwargs):
        assert not lock.locked(), "Review selection held the Plex playlist lock"
        calls.append(True)
        selected = real_select(*args, **kwargs)
        if change_during_read:
            with service.session_factory.begin() as session:
                session.execute(
                    update(InventoryRecordModel)
                    .where(InventoryRecordModel.id == ids[0])
                    .values(title="Changed while the scope was being planned")
                )
        return selected

    monkeypatch.setattr(plex_playlist_recipes, "_APPLY_LOCK", lock)
    monkeypatch.setattr(plex_playlist_recipes, "select_playlist_tracks", select_before_lock)
    if change_during_read:
        with pytest.raises(ValueError, match="preview is stale"):
            ops.execute(recipe_id, preview["confirmation_id"])
        assert not plex.lists
    else:
        assert ops.execute(recipe_id, preview["confirmation_id"])["status"] == "applied"
    assert calls == [True]


def test_a_saved_skipped_scope_serializes_ids_in_numeric_order(playlist_fixture) -> None:
    service, _plex, _, _ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)

    saved = ops.save(_skipped_review_recipe())
    stored = ops.recipes.get(saved["recipe_id"]).stored_document

    assert json.loads(stored)["rule"]["source_filter"]["skipped_ids"] == sorted(_SKIPPED)
