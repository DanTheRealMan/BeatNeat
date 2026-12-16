"""Optional setup choices use the one catalogue and preserve legacy speech answers."""

import tomllib
from pathlib import Path

import pytest

from beatneat.installer.options import AnswersError, InstallOptions, options_from_answers
from beatneat.optional_addons import ADDONS, addon_keys


def test_all_project_extras_have_one_complete_user_description() -> None:
    project = tomllib.loads((Path(__file__).parents[3] / "pyproject.toml").read_text())
    assert {addon.key for addon in ADDONS} == set(project["project"]["optional-dependencies"])
    for addon in ADDONS:
        assert addon.download in addon.setup_text
        assert addon.disk in addon.setup_text
        assert addon.licenses in addon.setup_text
        assert addon.compute in addon.setup_text
        assert "Can be added or removed later" in addon.setup_text
    assert InstallOptions().extras() == []
    assert addon_keys(["mood", "audio-analysis", "mood"]) == ["audio-analysis", "mood"]
    with pytest.raises(ValueError, match="Unknown optional add-on"):
        addon_keys(["other"])


def test_gather_optional_choices_without_losing_old_speech_answers() -> None:
    assert options_from_answers({"speech": True}).extras() == ["speech"]
    opts = options_from_answers({"addons": ["speech", "mood"]})
    assert opts.speech and opts.extras() == ["speech", "mood"]
    assert options_from_answers(opts.to_json()).extras() == opts.extras()
    with pytest.raises(AnswersError, match="Unknown optional add-on"):
        options_from_answers({"addons": ["bad-extra"]})
    with pytest.raises(AnswersError, match="must be a list"):
        options_from_answers({"addons": "speech,mood"})
