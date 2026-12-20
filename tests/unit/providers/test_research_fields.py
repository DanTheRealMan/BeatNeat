"""MusicBrainz research requests only the extra evidence enabled for this run."""

from types import SimpleNamespace

import pytest

from beatneat.providers.research_fields import ResearchFields


@pytest.mark.parametrize("disc", [False, True])
@pytest.mark.parametrize("sort", [False, True])
def test_independent_research_fields_and_older_settings(disc, sort):
    settings = SimpleNamespace(fill_missing_disc_titles=disc, fill_missing_sort_names=sort)
    assert ResearchFields.from_settings(settings) == ResearchFields(
        disc_titles=disc, sort_names=sort
    )
    assert ResearchFields.from_settings(SimpleNamespace()) == ResearchFields()
    assert (
        ResearchFields.from_settings(SimpleNamespace(fill_missing_sort_names="false"))
        == ResearchFields()
    )
