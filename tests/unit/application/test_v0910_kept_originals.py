"""0.9.10: Activity says where the originals of a conversion really are."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.application.test_format_conversion_transactions import (
    _OPTIONS,
    FakeCodec,
    _setup,
)

from beatneat.application.activity_feed import read_activity
from beatneat.application.format_conversion_preview import ConversionLocation


@pytest.mark.parametrize(
    ("location", "said"),
    [
        (ConversionLocation.REPLACE, "originals kept in the recovery folder"),
        (ConversionLocation.BESIDE, "originals left at their place"),
    ],
)
def test_a_conversion_says_where_its_originals_are(
    tmp_path: Path, location: ConversionLocation, said: str
) -> None:
    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Track.wav", codec, location=location)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )
    assert outcome.state == "COMMITTED"
    assert item.source.exists() == (location is ConversionLocation.BESIDE)

    (row,) = [
        entry for entry in read_activity(factory).entries if entry.journal == "format_conversion"
    ]

    assert row.detail.endswith(said)
