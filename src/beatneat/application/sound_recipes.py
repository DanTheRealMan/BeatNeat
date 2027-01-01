"""The saved recipes of the Sound workshop: a chain of steps with a name.

They stay in the app's settings table, on this computer. A recipe keeps its id when it is renamed
or changed, and counts its versions, so that a file can say which one it was made with.
"""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel
from beatneat.domain.sound_chain import (
    SoundChain,
    SoundChainError,
    from_document,
    to_document,
)
from beatneat.domain.sound_plan import RecipeNote

MAX_RECIPES: Final = 200
MAX_NAME_LENGTH: Final = 80
_PREFIX: Final = "sound-recipe-v1:"
_ID: Final = re.compile(r"[0-9a-f]{16}")
_UNREADABLE: Final = "This recipe could not be read. It may be from a newer BeatNeat."


class SoundRecipeError(ValueError):
    """A recipe that can't be saved, found or deleted. The message is a plain sentence."""


@dataclass(frozen=True, slots=True)
class SoundRecipe:
    """``chain`` is None when this BeatNeat can't read the steps; ``problem`` says so."""

    recipe_id: str
    name: str
    version: int
    changed_at: datetime
    chain: SoundChain | None
    problem: str | None = None

    def note(self) -> RecipeNote:
        return RecipeNote(self.recipe_id, self.name, self.version)

    def document(self) -> dict[str, Any]:
        return {
            "id": self.recipe_id,
            "name": self.name,
            "version": self.version,
            "chain": None if self.chain is None else to_document(self.chain),
            "note": self.problem,
            "changed_at": self.changed_at.isoformat(),
        }


class SoundRecipes:
    """The recipes in the caller's transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list(self) -> tuple[SoundRecipe, ...]:
        """By name. One that can't be read is listed too, so that it can be deleted."""

        rows = self._session.scalars(
            select(AppSettingModel).where(AppSettingModel.key.startswith(_PREFIX, autoescape=True))
        )
        return tuple(
            sorted((_read(row) for row in rows), key=lambda one: (one.name.casefold(), one.name))
        )

    def find(self, recipe_id: str) -> SoundRecipe | None:
        row = self._row(recipe_id)
        return None if row is None else _read(row)

    def get(self, recipe_id: str) -> SoundRecipe:
        found = self.find(recipe_id)
        if found is None:
            raise SoundRecipeError("That recipe is not there any more. Choose another one.")
        return found

    def save(self, name: str, chain: SoundChain, recipe_id: str | None = None) -> SoundRecipe:
        """Save a new recipe, or change the one with ``recipe_id``."""

        name = _name(name)
        if not chain.steps:
            raise SoundRecipeError("Choose at least one step before you save a recipe.")
        before = None if recipe_id is None else self.get(recipe_id)
        taken = [
            one
            for one in self.list()
            if one.recipe_id != recipe_id and _same(one.name) == _same(name)
        ]
        if taken:
            raise SoundRecipeError(f"There is a recipe named “{taken[0].name}” already.")
        if before is not None and (before.name, before.chain) == (name, chain):
            return before
        now = datetime.now(UTC)
        if before is None:
            count = select(func.count()).where(
                AppSettingModel.key.startswith(_PREFIX, autoescape=True)
            )
            if int(self._session.scalar(count) or 0) >= MAX_RECIPES:
                raise SoundRecipeError(
                    f"BeatNeat keeps at most {MAX_RECIPES} recipes. Delete one that you don't need."
                )
            recipe = SoundRecipe(secrets.token_hex(8), name, 1, now, chain)
            row = AppSettingModel(key=_PREFIX + recipe.recipe_id)
            self._session.add(row)
        else:
            recipe = replace(
                before,
                name=name,
                version=before.version + 1,
                changed_at=now,
                chain=chain,
                problem=None,
            )
            row = self._row(recipe.recipe_id) or AppSettingModel(key=_PREFIX + recipe.recipe_id)
        row.value = json.dumps(
            {"name": name, "version": recipe.version, "chain": to_document(chain)},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        row.updated_at = now
        return recipe

    def delete(self, recipe_id: str) -> SoundRecipe:
        recipe = self.get(recipe_id)
        self._session.delete(self._row(recipe_id))
        return recipe

    def _row(self, recipe_id: str) -> AppSettingModel | None:
        if not _ID.fullmatch(recipe_id):
            return None
        return self._session.get(AppSettingModel, _PREFIX + recipe_id)


def _read(row: AppSettingModel) -> SoundRecipe:
    recipe_id = row.key.removeprefix(_PREFIX)
    when = row.updated_at
    when = when.replace(tzinfo=UTC) if when.tzinfo is None else when
    values: object = None
    try:
        values = json.loads(row.value)
        if not isinstance(values, Mapping):
            raise SoundRecipeError(_UNREADABLE)
        chain = from_document(values.get("chain"))
    except (SoundChainError, SoundRecipeError, ValueError):
        named = values if isinstance(values, Mapping) else {}
        return SoundRecipe(
            recipe_id,
            str(named.get("name") or "A recipe that can't be read"),
            _version(named),
            when,
            None,
            _UNREADABLE,
        )
    return SoundRecipe(recipe_id, str(values.get("name") or ""), _version(values), when, chain)


def _version(values: Mapping[str, Any]) -> int:
    version = values.get("version")
    return version if type(version) is int and version > 0 else 1


def _name(value: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if (
        not name
        or len(name) > MAX_NAME_LENGTH
        or any(unicodedata.category(character).startswith("C") for character in name)
    ):
        raise SoundRecipeError(f"Use a name of 1 to {MAX_NAME_LENGTH} characters.")
    return name


def _same(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


__all__ = ["MAX_NAME_LENGTH", "MAX_RECIPES", "SoundRecipe", "SoundRecipeError", "SoundRecipes"]
