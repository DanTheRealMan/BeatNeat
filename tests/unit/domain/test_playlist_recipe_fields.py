"""New playlist ordering and metadata filters use the same saved recipe."""

from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput


def test_new_playlist_order_and_metadata_round_trip() -> None:
    data = {
        "name": "Morning tracks",
        "rule": {
            "metadata": [
                {"field": "album_artist", "operator": "contains", "value": "Asters"},
                {"field": "duration", "operator": "at_least", "value": 120},
            ],
        },
        "sort": {"field": "decade", "descending": True},
    }
    recipe = PlaylistRecipeInput.model_validate(data)
    assert recipe.rule is not None and recipe.rule.metadata[0].field == "album_artist"
    assert recipe.sort is not None and recipe.sort.field == "decade" and recipe.sort.descending
    assert PlaylistRecipeInput.model_validate_json(recipe.model_dump_json()) == recipe


def test_new_playlist_order_retains_a_repeatable_random_seed_for_the_exact_selection() -> None:
    data = {
        "name": "Morning tracks",
        "track_ids": [9, 8, 5, 3],
        "sort": {"field": "random", "seed": 49},
    }
    recipe = PlaylistRecipeInput.model_validate(data)
    assert recipe.track_ids == (9, 8, 5, 3)
    assert recipe.sort is not None and recipe.sort.seed == 49
    assert PlaylistRecipeInput.model_validate_json(recipe.model_dump_json()) == recipe


def test_caller_cannot_supply_the_location_of_a_playlist_plex_cache() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="current Library Plex cache"):
        PlaylistRecipeInput.model_validate(
            {
                "name": "Scoped tracks",
                "rule": {
                    "source_filter": {
                        "source": "library",
                        "filter": {
                            "browse": {
                                "plex": "any",
                                "plex_source": {
                                    "data_dir": "C:/Synthetic/Elsewhere",
                                    "configuration": "caller-provided",
                                },
                            },
                        },
                    }
                },
            }
        )
