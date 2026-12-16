"""0.7.96 part C (P3-3): the record step without repeated image decodes.

The reviewed-cover store keeps each picture's fingerprint in its index (with the object's size
and modification time), so a reviewer decision's cover reference is read without decoding the
image; a changed object is read, checked and fingerprinted again; the parsed index is kept in
memory by the index file's size and modification time; a held discovery is hashed once. A
temporary store and the synthetic UAT seed; no network.
"""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

import beatneat.application.reviewed_cover_store as store_module
import beatneat.automation.service as automation_module
from beatneat.application.reviewed_cover_store import ReviewedCoverStore
from beatneat.automation.reviewed_cover_evidence import CoverFingerprint, cover_fingerprint
from beatneat.automation.service import _ArtworkDiscoveryCacheEntry
from beatneat.providers.artwork import validate_artwork_bytes

URL = "https://coverartarchive.org/release/r/1-500.jpg"


def _jpeg(size: int, colour: tuple[int, int, int] = (200, 40, 40)) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (size, size), colour)
    for x in range(size // 2):
        image.putpixel((x, x), (10, 10, 10))
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


class _Counting:
    """A fingerprinter that counts its decodes."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, data: bytes) -> dict[str, Any] | None:
        self.calls += 1
        fingerprint = cover_fingerprint(data)
        return None if fingerprint is None else fingerprint.document()


def _put(store: ReviewedCoverStore, data: bytes) -> str:
    image = validate_artwork_bytes(url=URL, content_type="image/jpeg", data=data, final_url=URL)
    return store.put(image, pins=(hashlib.sha256(data).hexdigest(),)).sha256


@pytest.fixture(autouse=True)
def _fresh_index_cache() -> Iterator[None]:
    store_module._INDEX_CACHE.clear()
    yield
    store_module._INDEX_CACHE.clear()


def test_the_index_fingerprint_is_used_without_a_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counting = _Counting()
    store = ReviewedCoverStore(tmp_path / "covers", fingerprinter=counting)
    data = _jpeg(320)
    digest = _put(store, data)
    assert counting.calls == 1  # taken once, when the cover was stored

    def no_decode(**_kwargs: Any) -> Any:
        raise AssertionError("the index answers without reading the image")

    monkeypatch.setattr(store_module, "validate_artwork_bytes", no_decode)
    found = store.fingerprint_for_pin(digest)

    assert found is not None and found.source == "index" and found.exact
    expected = cover_fingerprint(data)
    assert CoverFingerprint.from_document(found.document) == expected
    assert counting.calls == 1


def test_the_fingerprint_survives_a_restart(tmp_path: Path) -> None:
    data = _jpeg(300)
    digest = _put(ReviewedCoverStore(tmp_path / "covers", fingerprinter=_Counting()), data)
    store_module._INDEX_CACHE.clear()  # another process: nothing in memory

    counting = _Counting()
    found = ReviewedCoverStore(tmp_path / "covers", fingerprinter=counting).fingerprint_for_pin(
        digest
    )

    assert found is not None and found.source == "index" and counting.calls == 0


def test_a_changed_store_object_is_checked_again(tmp_path: Path) -> None:
    counting = _Counting()
    store = ReviewedCoverStore(tmp_path / "covers", fingerprinter=counting)
    data = _jpeg(280)
    digest = _put(store, data)
    obj = tmp_path / "covers" / "objects" / digest[:2] / digest

    # The same bytes with a new modification time: read, checked and fingerprinted again.
    status = obj.stat()
    os.utime(obj, ns=(status.st_atime_ns, status.st_mtime_ns + 5_000_000_000))
    again = store.fingerprint_for_pin(digest)
    assert again is not None and again.source == "decoded" and counting.calls == 2
    # ... and remembered: the next lookup reads the index.
    assert store.fingerprint_for_pin(digest).source == "index"  # type: ignore[union-attr]

    # Other bytes under the object's name are never answered.
    obj.write_bytes(_jpeg(280, (10, 200, 10)))
    assert store.fingerprint_for_pin(digest) is None


def test_an_older_entry_is_fingerprinted_once(tmp_path: Path) -> None:
    data = _jpeg(260)
    digest = _put(ReviewedCoverStore(tmp_path / "covers"), data)  # 0.7.95: no fingerprint
    counting = _Counting()
    store = ReviewedCoverStore(tmp_path / "covers", fingerprinter=counting)

    first = store.fingerprint_for_pin(digest)
    second = store.fingerprint_for_pin(digest)

    assert first is not None and first.source == "decoded"
    assert second is not None and second.source == "index" and counting.calls == 1
    # A store without a fingerprinter answers nothing (callers decode as before).
    assert ReviewedCoverStore(tmp_path / "covers").fingerprint_for_pin(digest) is None


def test_the_parsed_index_is_kept_while_the_file_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ReviewedCoverStore(tmp_path / "covers", fingerprinter=_Counting())
    digest = _put(store, _jpeg(240))
    parsed: list[int] = []
    original = ReviewedCoverStore._parse_index

    def counted(self: ReviewedCoverStore) -> dict[str, Any]:
        parsed.append(1)
        return original(self)

    monkeypatch.setattr(ReviewedCoverStore, "_parse_index", counted)
    for _ in range(5):
        assert store.has_pin(digest)
        assert store.fingerprint_for_pin(digest) is not None
    assert parsed == []  # the save left the parsed index in memory
    other = _put(store, _jpeg(250, (0, 0, 200)))
    store_module._INDEX_CACHE.clear()
    assert store.has_pin(other) and store.has_pin(digest)
    assert len(parsed) == 1


def test_the_service_reads_a_pin_reference_from_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "v0796c-store-index")
    try:
        service = library.service
        store = service._reviewed_cover_store()
        assert store is not None
        data = _jpeg(330)
        digest = _put(store, data)
        expected = cover_fingerprint(data)

        def no_decode(_data: bytes) -> Any:
            raise AssertionError("the store's index answers the pin")

        monkeypatch.setattr(automation_module, "cover_fingerprint", no_decode)
        known = service._known_pin_fingerprint(digest, store)

        assert known == (expected, "reviewed_cover_store")
        assert service._pin_reference_hashes(
            digest, viewed_perceptual_hash=None, store=store, for_verification=True
        ) == [("reviewed_cover_store", expected.perceptual_hash)]  # type: ignore[union-attr]
    finally:
        library.close()


def test_a_held_discovery_is_looked_through_only_for_its_own_previews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "v0796c-held")
    try:
        service = library.service
        data = _jpeg(120)
        digest = hashlib.sha256(data).hexdigest()
        discovery: Any = SimpleNamespace(
            candidates=(SimpleNamespace(thumbnail=SimpleNamespace(data=data)),)
        )

        def held(thumbnails: frozenset[str] | None) -> list[bytes]:
            service._artwork_discovery_cache = {
                ("path", "candidate"): _ArtworkDiscoveryCacheEntry(
                    expires_at=10**12,
                    source_size=1,
                    source_mtime_ns=1,
                    discovery=discovery,
                    thumbnail_sha256=thumbnails,
                )
            }
            return service._held_preview_bytes(digest)

        assert held(frozenset({digest})) == [data]
        assert held(None) == [data]  # not known: hashed as before
        assert held(frozenset({"0" * 64})) == []  # skipped without hashing
    finally:
        library.close()


def test_the_record_step_reports_its_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    library = Library(tmp_path, monkeypatch, "v0796c-record-timing")
    try:
        library.service.update_settings({"tranche_pilot_size": 0})
        done = library.run(
            [
                {
                    "path": str(library.paths[0]),
                    "decision": "candidate",
                    "release_id": RELEASE,
                    "note": "The first release.",
                },
                {"path": str(library.paths[2]), "decision": "keep", "note": "Right as it is."},
            ],
            name="record timing",
        )
        assert done["status"] == "completed"
        record = done["receipt"]["timing"]["steps"]["record"]
        assert record["recorded_count"] == 2 and record["record_seconds"] >= 0
    finally:
        library.close()
