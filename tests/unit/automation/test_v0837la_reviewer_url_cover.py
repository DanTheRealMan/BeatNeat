"""0.8.37 (part LA): a cover a reviewer chose by URL is recognised as the reviewer's.

The store-graphic gate keeps a track whose current cover a reviewer chose. Until 0.8.37 only a
cover-only write and a reviewer's image file counted: a reviewer's image URL written with
``artwork.embed`` could not be told from a discovered cover, so the hold asked again on every
pass. Its provenance's image id is the reviewer URL's own, which no discovered cover has. A
cover written before the file was renamed counts too. Synthetic UAT sandbox, fake network.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0752_reviewer_artwork import (
    _CAA_URL,
    _FakeTransport,
    _image,
    _open,
    _url_service,
    seeded,  # noqa: F401
)

import beatneat.automation.service as automation_module
from beatneat.automation.service import _reviewer_url_provenance
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.reviewer_artwork import reviewer_url_image_id


def test_a_reviewer_url_cover_is_the_reviewers_also_after_a_rename(
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _image("JPEG", size=(400, 400))
    transport = _FakeTransport(body)
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _url_service(transport),
    )
    service = _open(seeded, monkeypatch)
    try:
        source = Path(seeded.source_path)
        assert service._current_cover_is_reviewers(source) is False
        preview = service.preview_artwork_embed(
            source,
            seeded.candidate_id,
            image_url=_CAA_URL,
            sha256=hashlib.sha256(body).hexdigest(),
            scope="exact",
        )
        service.execute_artwork_embed(
            source,
            seeded.candidate_id,
            image_url=_CAA_URL,
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
        assert service._current_cover_is_reviewers(source) is True

        # The file is renamed after its cover was written: the snapshot names the former path.
        renamed = source.with_name("Renamed - Track.mp3")
        source.rename(renamed)
        stat = renamed.stat()
        with service.session_factory.begin() as session:
            InventoryRepository(session).relocate_filename_only(
                source_path=source,
                target_path=renamed,
                size_bytes=stat.st_size,
                modified_time_ns=stat.st_mtime_ns,
            )
        assert service._current_cover_is_reviewers(renamed) is True
    finally:
        service.close()


def test_only_a_reviewer_urls_own_image_id_counts() -> None:
    reviewer = {
        "provider_key": "coverartarchive",
        "candidate_id": str(reviewer_url_image_id(_CAA_URL)),
        "expected_url": _CAA_URL,
    }
    discovered = {**reviewer, "candidate_id": "12345"}
    elsewhere = {**reviewer, "provider_key": "local"}
    assert _reviewer_url_provenance(reviewer) is True
    assert _reviewer_url_provenance(discovered) is False
    assert _reviewer_url_provenance(elsewhere) is False
    assert _reviewer_url_provenance({"provider_key": "coverartarchive"}) is False
