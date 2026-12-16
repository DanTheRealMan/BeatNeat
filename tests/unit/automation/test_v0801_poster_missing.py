"""0.8.1 (unreleased): a Plex poster that cannot be fetched is no synchronized poster.

Example: 124 albums pointed at poster images Plex no longer had
(``/library/metadata/<k>/thumb/<ts>`` answered HTTP 404) and 18 had none while their files embed
good covers; ``plex.check`` said ``presence_only`` and called them synchronized, ``plex.sync`` saw
the poster "present", and no resync uploaded the cover. Later, after a cover-only write Plex
re-created "The Sign" under a new rating key (284328 -> 333023) with a 300 px poster, and "Can't Be
Tamed"'s poster link answered 404 right after the write; uploading to the album's current key
fixed both. The Plex server here is the synthetic in-process fake of the 0.7.43 folder-art tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from tests.unit.application.test_v0743_folder_art import cover_image, write_track
from tests.unit.automation.test_v0743_folder_art_operations import FakePlex, _service, _with_plex

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_poster_state import upload_copy
from beatneat.automation.service import AutomationService

COVER = cover_image(5, size=600)
SMALL = cover_image(5, size=100)


class PosterPlex(FakePlex):
    """The 0.7.43 fake, with posters that answer HTTP 404 and albums Plex re-keys on upload."""

    def __init__(self) -> None:
        super().__init__()
        self.gone: set[str] = set()
        # album -> (new album key, poster bytes it shows) on the first upload to it.
        self.rekey_on_upload: dict[str, tuple[str, bytes]] = {}
        # albums whose first upload leaves a poster link answering 404.
        self.broken_upload: set[str] = set()
        self.never_applies: set[str] = set()

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        path = urlparse(url).path
        if "/thumb/" in path and (path in self.gone or path not in self.images):
            raise PlexIntegrationError("Plex rejected the request with HTTP 404.")
        return super().__call__(method, url, headers, _t, _m)

    def upload(
        self, _method: str, url: str, _headers: Mapping[str, str], _t: float, _m: int, body: bytes
    ) -> bytes:
        album = urlparse(url).path.split("/")[3]
        self.uploads.append(album)
        if album in self.never_applies:
            return b""
        if album in self.rekey_on_upload:
            new_key, shown = self.rekey_on_upload.pop(album)
            for track in self.tracks.values():
                if track["album"] == album:
                    track["album"] = new_key
            self.set_poster(new_key, shown)
            return b""
        self.set_poster(album, body)
        if album in self.broken_upload:
            self.broken_upload.discard(album)
            thumb = self.album_thumb[album]
            assert thumb is not None
            self.gone.add(thumb)
        return b""


def _album(tmp_path: Path) -> tuple[AutomationService, Path, list[Path], PosterPlex]:
    service, library = _service(tmp_path)
    folder = library / "Ace of Base" / "The Sign"
    paths = [
        write_track(
            folder / f"Ace of Base - {title}.mp3",
            album="The Sign",
            artist="Ace of Base",
            album_artist="Ace of Base",
            title=title,
            cover=COVER,
        )
        for title in ("All That She Wants", "The Sign")
    ]
    service.add_root(library)
    service.scan(roots=[library])
    plex = PosterPlex()
    for key, path in enumerate(paths, start=1):
        plex.add(
            str(key),
            file="/music/" + "/".join(path.relative_to(library).parts),
            album="284328",
            title=path.stem.split(" - ", 1)[1],
            artist="Ace of Base",
            album_title="The Sign",
        )
    return service, library, paths, plex


def _broken_poster(plex: PosterPlex) -> None:
    plex.set_poster("284328", COVER)
    thumb = plex.album_thumb["284328"]
    assert thumb is not None
    plex.gone.add(thumb)


def _items(service: AutomationService, paths: list[Path]) -> list[dict[str, Any]]:
    return list(service.compare_plex(paths, verify_artwork_content=True)["items"])


def test_a_poster_answering_404_is_poster_missing_and_a_difference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, paths, plex = _album(tmp_path)
    _broken_poster(plex)
    _with_plex(service, library, monkeypatch, plex)
    try:
        items = _items(service, paths)
    finally:
        service.close()

    for item in items:
        assert item["status"] == "different"
        assert item["artwork_content_status"] == "poster_missing"
        assert list(item["differences"]["artwork"]) == [
            "present · media image",
            "missing · Plex poster cannot be fetched",
        ]
        assert item["poster_finding"]["state"] == "missing"


def test_presence_only_keeps_the_080_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, paths, plex = _album(tmp_path)
    _broken_poster(plex)
    service.update_settings({"plex_check_unfetchable_poster": "presence_only"})
    _with_plex(service, library, monkeypatch, plex)
    try:
        items = _items(service, paths)
    finally:
        service.close()

    assert {item["status"] for item in items} == {"synchronized"}
    assert {item["artwork_content_status"] for item in items} == {"presence_only"}
    assert all("poster_finding" not in item for item in items)


def test_an_album_without_a_poster_is_poster_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, paths, plex = _album(tmp_path)
    plex.set_poster("284328", None)
    _with_plex(service, library, monkeypatch, plex)
    try:
        items = _items(service, paths)
    finally:
        service.close()

    for item in items:
        assert item["status"] == "different" and "artwork" in item["differences"]
        assert item["artwork_content_status"] == "poster_missing"
        assert item["poster_finding"]["state"] == "none"


@pytest.mark.parametrize(
    ("setting", "status", "content"),
    [
        ("smaller_is_different", "different", "different_image"),
        ("ignore", "synchronized", "same_image"),
    ],
)
def test_a_much_smaller_poster_of_the_same_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str, status: str, content: str
) -> None:
    service, library, paths, plex = _album(tmp_path)
    plex.set_poster("284328", SMALL)
    service.update_settings({"plex_check_poster_size": setting})
    _with_plex(service, library, monkeypatch, plex)
    try:
        items = _items(service, paths)
    finally:
        service.close()

    assert {item["status"] for item in items} == {status}
    assert {item["artwork_content_status"] for item in items} == {content}
    if setting == "smaller_is_different":
        finding = items[0]["poster_finding"]
        assert finding["state"] == "smaller"
        assert finding["poster_size"] == [100, 100] and finding["cover_size"] == [600, 600]


def _poster_step(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    return service._plex_artwork_recheck_now(list(paths), is_cancelled=None)


def test_the_poster_step_uploads_to_the_re_keyed_album_and_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first upload makes Plex re-create the album under a new key with a 300 px poster
    # (for example "The Sign", 284328 -> 333023); the step reads the album again and uploads
    # to the new key, then the poster is the cover.
    service, library, paths, plex = _album(tmp_path)
    _broken_poster(plex)
    plex.rekey_on_upload["284328"] = ("333023", SMALL)
    _with_plex(service, library, monkeypatch, plex)
    try:
        result = _poster_step(service, paths)
        after = _items(service, paths)
    finally:
        service.close()

    assert plex.uploads[0] == "284328" and "333023" in plex.uploads
    assert result["status"] == "resynchronized"
    # plex.sync's own convergence pass already uploads again to the re-keyed album; the step's
    # fetch-back then finds the cover.
    assert result["upload_attempts"][-1]["not_applied_count"] == 0
    assert {item["artwork_content_status"] for item in after} == {"same_image"}
    assert {item["artwork_rating_key"] for item in after} == {"333023"}


def test_a_poster_link_answering_404_after_the_upload_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Example: "Can't Be Tamed"'s poster link answered 404 right after the write.
    service, library, paths, plex = _album(tmp_path)
    _broken_poster(plex)
    plex.broken_upload.add("284328")
    _with_plex(service, library, monkeypatch, plex)
    try:
        result = _poster_step(service, paths)
    finally:
        service.close()

    assert result["status"] == "resynchronized"
    assert result["upload_attempts"][-1]["not_applied_count"] == 0
    assert plex.uploads.count("284328") >= 2


def test_a_poster_that_never_applies_is_reported_poster_not_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, paths, plex = _album(tmp_path)
    _broken_poster(plex)
    plex.never_applies.add("284328")
    _with_plex(service, library, monkeypatch, plex)
    try:
        result = _poster_step(service, paths)
    finally:
        service.close()

    assert result["status"] == "poster_not_applied"
    assert sorted(result["poster_not_applied_paths"]) == sorted(str(path) for path in paths)
    assert result["poster_not_applied"]["next_step"]["operation"] == "plex.check"
    assert len(result["upload_attempts"]) == 2
    seen = result["upload_attempts"][-1]["seen"]
    assert {entry["artwork_content_status"] for entry in seen} == {"poster_missing"}


def test_plex_sync_attention_names_a_poster_that_did_not_take() -> None:
    attention = AutomationService._plex_attention_items(
        {
            "items": [
                {
                    "status": "different",
                    "source_path": "C:/Music/a.mp3",
                    "differences": {"artwork": ["present", "missing"]},
                    "artwork_content_status": "poster_missing",
                },
                {
                    "status": "different",
                    "source_path": "C:/Music/b.mp3",
                    "differences": {"title": ["x", "y"]},
                },
            ]
        }
    )

    kinds = {item["path"]: item.get("kind") for item in attention}
    assert kinds == {"C:/Music/a.mp3": "poster_not_applied", "C:/Music/b.mp3": None}
    assert all(item["status"] == "different" for item in attention)


def test_the_upload_copy_of_a_cover_over_10_mb_is_a_bounded_jpeg() -> None:
    from io import BytesIO
    from random import Random

    from PIL import Image

    rng = Random(7)
    noise = Image.frombytes("RGB", (2842, 2842), rng.randbytes(2842 * 2842 * 3))
    buffer = BytesIO()
    noise.save(buffer, format="PNG")
    original = buffer.getvalue()
    assert len(original) > 10_000_000

    copy = upload_copy(original, "image/png", max_pixels=3000, quality=90)

    assert copy.reencoded and copy.mime_type == "image/jpeg"
    assert len(copy.data) <= 10_000_000
    assert copy.width is not None and max(copy.width, copy.height or 0) <= 3000
