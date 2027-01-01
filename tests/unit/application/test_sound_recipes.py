"""Saved recipes: they keep their id, count their versions and are never lost in silence."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.sound_recipes import SoundRecipeError, SoundRecipes
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.domain.sound_chain import LimiterStep, RumbleStep, SaveStep, SoundChain

FLAC = SoundChain(steps=(SaveStep(),))
CLEAN = SoundChain(steps=(RumbleStep(), LimiterStep(), SaveStep()))


@pytest.fixture
def sessions(tmp_path: Path) -> SessionFactory:
    engine = create_database(tmp_path / "recipes.db")
    return create_session_factory(engine)


def test_a_recipe_keeps_its_id_and_counts_its_versions(sessions: SessionFactory) -> None:
    with sessions.begin() as session:
        first = SoundRecipes(session).save("  To   FLAC ", FLAC)
    assert (first.name, first.version) == ("To FLAC", 1)
    with sessions.begin() as session:
        recipes = SoundRecipes(session)
        assert recipes.save("To FLAC", FLAC, first.recipe_id) == recipes.get(first.recipe_id)
        changed = recipes.save("Clean copy", CLEAN, first.recipe_id)
        recipes.save("another", FLAC)
    assert (changed.recipe_id, changed.version) == (first.recipe_id, 2)
    with sessions() as session:
        listed = SoundRecipes(session).list()
    assert [one.name for one in listed] == ["another", "Clean copy"]
    assert listed[1].chain == CLEAN
    note = listed[1].note()
    assert (note.recipe_id, note.name, note.version) == (first.recipe_id, "Clean copy", 2)
    with sessions.begin() as session:
        SoundRecipes(session).delete(first.recipe_id)
    with sessions() as session:
        assert SoundRecipes(session).find(first.recipe_id) is None
        with pytest.raises(SoundRecipeError, match="not there any more"):
            SoundRecipes(session).get(first.recipe_id)


@pytest.mark.parametrize("name", ["", "   ", "a" * 81, "one\x07two"])
def test_a_name_that_doesn_t_fit_is_refused(sessions: SessionFactory, name: str) -> None:
    with sessions.begin() as session, pytest.raises(SoundRecipeError, match="Use a name"):
        SoundRecipes(session).save(name, FLAC)


def test_two_recipes_never_share_a_name_and_an_empty_chain_is_none(
    sessions: SessionFactory,
) -> None:
    with sessions.begin() as session:
        recipes = SoundRecipes(session)
        recipes.save("Vinyl", FLAC)
        with pytest.raises(SoundRecipeError, match="named “Vinyl” already"):
            recipes.save("VINYL", CLEAN)
        with pytest.raises(SoundRecipeError, match="at least one step"):
            recipes.save("Nothing", SoundChain())
        with pytest.raises(SoundRecipeError, match="not there any more"):
            recipes.save("Gone", FLAC, "0" * 16)
        with pytest.raises(SoundRecipeError, match="not there any more"):
            recipes.delete("../settings")


def test_a_recipe_of_a_newer_version_is_listed_and_can_be_deleted(
    sessions: SessionFactory,
) -> None:
    with sessions.begin() as session:
        saved = SoundRecipes(session).save("Newer", FLAC)
        row = session.get(AppSettingModel, f"sound-recipe-v1:{saved.recipe_id}")
        assert row is not None
        row.value = '{"name":"Newer","version":3,"chain":{"version":2,"steps":[]}}'
    with sessions.begin() as session:
        recipes = SoundRecipes(session)
        only = recipes.list()[0]
        assert (only.name, only.version, only.chain) == ("Newer", 3, None)
        assert only.document()["note"].startswith("This recipe could not be read")
        recipes.delete(only.recipe_id)
        assert recipes.list() == ()


@pytest.mark.parametrize("step", ['{"step":[]}', '{"step":{}}', '{"step":7}', "{}", "[]", "3"])
def test_a_broken_recipe_stands_in_the_list_and_can_be_deleted(
    sessions: SessionFactory, step: str
) -> None:
    with sessions.begin() as session:
        recipes = SoundRecipes(session)
        recipes.save("Good", FLAC)
        broken = recipes.save("Vinyl", CLEAN)
        row = session.get(AppSettingModel, f"sound-recipe-v1:{broken.recipe_id}")
        assert row is not None
        row.value = f'{{"name":"Vinyl","version":1,"chain":{{"version":1,"steps":[{step}]}}}}'
    with sessions.begin() as session:
        recipes = SoundRecipes(session)
        listed = recipes.list()
        assert [(one.name, one.chain) for one in listed] == [("Good", FLAC), ("Vinyl", None)]
        assert listed[1].problem
        assert recipes.delete(broken.recipe_id).name == "Vinyl"
        assert [one.name for one in recipes.list()] == ["Good"]
