"""Immutable selected Review cohort scope validation."""

import pytest

from beatneat.application.cohort_service import AlbumCohortScope


def test_album_cohort_scope_accepts_two_and_five_hundred_unique_ids() -> None:
    assert AlbumCohortScope((1, 2)).inventory_record_ids == (1, 2)
    assert len(AlbumCohortScope(tuple(range(1, 501))).inventory_record_ids) == 500


@pytest.mark.parametrize(
    "inventory_record_ids",
    [
        (),
        (1,),
        tuple(range(1, 502)),
        (1, 1),
        (True, 2),
        (0, 2),
        (-1, 2),
        [1, 2],
    ],
)
def test_album_cohort_scope_rejects_invalid_id_sets(inventory_record_ids: object) -> None:
    with pytest.raises(ValueError):
        AlbumCohortScope(inventory_record_ids)  # type: ignore[arg-type]
