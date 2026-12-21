"""Local Plex path comparisons follow the host's path identity rules."""

import os

import pytest

plex_path_cases = pytest.mark.parametrize(
    "case_variant",
    [
        pytest.param(False, id="exact"),
        pytest.param(
            True,
            id="windows-case",
            marks=pytest.mark.skipif(
                os.name != "nt", reason="Only Windows folds case for local Plex paths."
            ),
        ),
    ],
)
