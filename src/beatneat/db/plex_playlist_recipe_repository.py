"""Database-only saved recipes. The change journal grants playlist write authority."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import time
from typing import TYPE_CHECKING
from unicodedata import normalize
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from beatneat.db.plex_repair_journal import validate_hex_id
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker


@dataclass(frozen=True, slots=True)
class SavedPlaylistRecipe:
    recipe_id: str
    data: PlaylistRecipeInput
    stored_document: str = field(repr=False, compare=False)


_PREVIEW_LIFETIME_SECONDS = 3600
_MAX_RECIPE_DOCUMENT_LENGTH = 32_768


def _encode_recipe(data: PlaylistRecipeInput) -> str:
    document = data.model_dump_json()
    if len(document) > _MAX_RECIPE_DOCUMENT_LENGTH and data.track_ids:
        # Preserve order. Store consecutive inventory IDs as [first, count] within
        # the existing JSON constraint. Never trim or reorder a selection to fit.
        runs: list[list[int]] = []
        for key in data.track_ids:
            if runs and runs[-1][0] + runs[-1][1] == key:
                runs[-1][1] += 1
            else:
                runs.append([key, 1])
        value = data.model_dump(mode="json", exclude={"track_ids"})
        value["track_runs"] = runs
        document = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if len(document) > _MAX_RECIPE_DOCUMENT_LENGTH:
        raise ValueError(
            "This recipe is too large to save. Narrow the imported filter "
            "or select the tracks to include."
        )
    return document


def _decode_recipe(document: str) -> PlaylistRecipeInput:
    value = json.loads(document)
    if not isinstance(value, dict) or "track_runs" not in value:
        return PlaylistRecipeInput.model_validate_json(document)
    runs = value.pop("track_runs")
    problem = "The saved song selection is damaged."
    if "track_ids" in value or not isinstance(runs, list) or not runs:
        raise ValueError(problem)
    tracks: list[int] = []
    for run in runs:
        if not isinstance(run, list) or len(run) != 2:
            raise ValueError(problem)
        first, count = run
        if (
            type(first) is not int
            or type(count) is not int
            or first < 1
            or not 1 <= count <= 1_000_000 - len(tracks)
        ):
            raise ValueError(problem)
        tracks.extend(range(first, first + count))
    return PlaylistRecipeInput.model_validate({**value, "track_ids": tracks})


class PlaylistRecipeRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, recipe_id: str) -> SavedPlaylistRecipe:
        recipe = self.find(recipe_id)
        if recipe is None:
            raise ValueError("The saved playlist recipe could not be found.")
        return recipe

    def find(self, recipe_id: str) -> SavedPlaylistRecipe | None:
        validate_hex_id(recipe_id, "The playlist recipe id")
        with self._sessions() as session:
            value = session.execute(
                text("SELECT recipe_document FROM plex_playlist_recipes WHERE recipe_id = :id"),
                {"id": recipe_id},
            ).scalar_one_or_none()
        if value is None:
            return None
        return SavedPlaylistRecipe(recipe_id, _decode_recipe(value), value)

    def listing(self, limit: int) -> tuple[SavedPlaylistRecipe, ...]:
        if not 1 <= limit <= 500:
            raise ValueError("Playlist recipe listing accepts 1 to 500 recipes.")
        with self._sessions() as session:
            rows = session.execute(
                text("""
                    SELECT recipe_id, recipe_document FROM plex_playlist_recipes
                    ORDER BY name_key, recipe_id LIMIT :limit
                """),
                {"limit": limit},
            ).all()
        return tuple(
            SavedPlaylistRecipe(
                row.recipe_id,
                _decode_recipe(row.recipe_document),
                row.recipe_document,
            )
            for row in rows
        )

    def save(self, data: PlaylistRecipeInput, recipe_id: str | None) -> SavedPlaylistRecipe:
        updating = recipe_id is not None
        identifier = recipe_id or uuid4().hex
        validate_hex_id(identifier, "The playlist recipe id")
        document = _encode_recipe(data)
        args = {
            "id": identifier,
            "name": data.name,
            "name_key": normalize("NFKC", data.name).casefold(),
            "recipe": document,
            "updated": datetime.now(UTC),
        }
        try:
            with self._sessions.begin() as session:
                if updating:
                    rows = session.execute(
                        text("""
                            UPDATE plex_playlist_recipes
                            SET name = :name, name_key = :name_key, recipe_document = :recipe,
                                updated_at = :updated
                            WHERE recipe_id = :id RETURNING recipe_id
                        """),
                        args,
                    ).scalar_one_or_none()
                    if rows is None:
                        raise ValueError("The saved playlist recipe could not be found.")
                else:
                    session.execute(
                        text("""
                            INSERT INTO plex_playlist_recipes (
                                recipe_id, name, name_key, recipe_document, updated_at
                            ) VALUES (:id, :name, :name_key, :recipe, :updated)
                        """),
                        args,
                    )
        except IntegrityError as exc:
            if str(exc.orig) == "UNIQUE constraint failed: plex_playlist_recipes.name_key":
                raise ValueError("A saved Plex playlist recipe already uses that name.") from exc
            raise
        return SavedPlaylistRecipe(identifier, data, document)

    def issue_preview(self, recipe_id: str, confirmation_id: str) -> None:
        """Keep the latest exact confirmation for each recipe for at most one hour."""
        with self._sessions.begin() as session:
            session.execute(
                text("""
                    INSERT INTO plex_playlist_previews (recipe_id, confirmation_id, expires_at)
                    VALUES (:id, :confirmation, :expires)
                    ON CONFLICT (recipe_id) DO UPDATE SET
                        confirmation_id = excluded.confirmation_id, expires_at = excluded.expires_at
                """),
                {
                    "id": recipe_id,
                    "confirmation": confirmation_id,
                    "expires": int(time()) + _PREVIEW_LIFETIME_SECONDS,
                },
            )

    def delete_confirmed(self, recipe: SavedPlaylistRecipe, confirmation_id: str) -> bool:
        """Delete only the previewed recipe and let its pending preview cascade."""
        with self._sessions.begin() as session:
            return (
                session.execute(
                    text("""
                        DELETE FROM plex_playlist_recipes
                        WHERE recipe_id = :id AND recipe_document = :recipe AND EXISTS (
                            SELECT 1 FROM plex_playlist_previews
                            WHERE recipe_id = :id AND confirmation_id = :confirmation
                              AND expires_at > :now
                        )
                        RETURNING recipe_id
                    """),
                    {
                        "id": recipe.recipe_id,
                        "recipe": recipe.stored_document,
                        "confirmation": confirmation_id,
                        "now": int(time()),
                    },
                ).scalar_one_or_none()
                is not None
            )

    def consume_preview(self, recipe: SavedPlaylistRecipe, confirmation_id: str) -> bool:
        """Claim one issued preview only while the saved recipe still equals its snapshot."""
        with self._sessions.begin() as session:
            return (
                session.execute(
                    text("""
                        DELETE FROM plex_playlist_previews
                        WHERE recipe_id = :id AND confirmation_id = :confirmation
                          AND expires_at > :now AND EXISTS (
                              SELECT 1 FROM plex_playlist_recipes
                              WHERE recipe_id = :id AND recipe_document = :recipe
                          )
                        RETURNING recipe_id
                    """),
                    {
                        "id": recipe.recipe_id,
                        "confirmation": confirmation_id,
                        "now": int(time()),
                        "recipe": recipe.stored_document,
                    },
                ).scalar_one_or_none()
                is not None
            )

    def bind_if_current(self, recipe: SavedPlaylistRecipe, playlist_key: str | None) -> bool:
        with self._sessions.begin() as session:
            result = session.execute(
                text("""
                    UPDATE plex_playlist_recipes SET recipe_document = :next, updated_at = :updated
                    WHERE recipe_id = :id AND recipe_document = :expected RETURNING recipe_id
                """),
                {
                    "id": recipe.recipe_id,
                    "expected": recipe.stored_document,
                    "next": _encode_recipe(
                        recipe.data.model_copy(update={"playlist_key": playlist_key})
                    ),
                    "updated": datetime.now(UTC),
                },
            ).scalar_one_or_none()
        return result is not None
