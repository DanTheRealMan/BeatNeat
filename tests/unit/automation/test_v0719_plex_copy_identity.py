"""v0.7.19: plex.compare/plex.sync never bind a renamed copy to its original's Plex item.

The copy's new name differed from the untouched original's only by typography, both files stayed
on disk, and the persistent path-identity cache kept the cross mapping, so every later sync of the
copy overwrote the original's Plex metadata while Plex's own item for the copy stayed misfiled.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.settings_repository import plex_configuration_signature

ORIGINAL = "Spoon - Don't You Evah.mp3"
RIGHT_QUOTE = chr(0x2019)
COPY = f"Spoon - Don{RIGHT_QUOTE}t You Evah.mp3"
RENAMED = f"Spoon - The Way We Get By{RIGHT_QUOTE}.mp3"
RENAMED_OLD = "Spoon - The Way We Get By'.mp3"


class _Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class _Plex:
    """A fake Plex server; its ``file=`` filter folds typography like a real server's does."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.requests: list[str] = []

    @staticmethod
    def _fold(value: str) -> str:
        return value.replace(RIGHT_QUOTE, "'").replace(chr(0x2010), "-").casefold()

    def __call__(
        self, _method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        self.requests.append(url)
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if parsed.path.startswith("/library/metadata/"):
            wanted = parsed.path.split("/")[3].split(",")
            items = [(key, path) for key, path in self.items.items() if key in wanted]
        elif "file" in query:
            items = [
                (key, path)
                for key, path in self.items.items()
                if self._fold(path) == self._fold(query["file"][0])
            ]
        else:
            items = list(self.items.items())
        start = int(headers.get("X-Plex-Container-Start", "0"))
        page = items[start:]
        return json.dumps(
            {
                "MediaContainer": {
                    "offset": start,
                    "size": len(page),
                    "totalSize": len(items),
                    "Metadata": [
                        {
                            "ratingKey": key,
                            "title": "Don't You Evah",
                            "originalTitle": "Spoon",
                            "grandparentTitle": "Spoon",
                            "parentTitle": "Kill the Moonlight",
                            "originallyAvailableAt": "2002-08-20",
                            "Media": [{"Part": [{"file": path}]}],
                        }
                        for key, path in page
                    ],
                }
            }
        ).encode()


def _settings(tmp_path: Path) -> UserSettings:
    return UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(tmp_path / "library"),
        plex_server_root="/music",
    )


def _record(path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        path=path,
        title="Don't You Evah",
        artist="Spoon",
        album_artist="Spoon",
        album="Kill the Moonlight",
        date="2002",
        year=2002,
        artwork_count=0,
        status="ok",
    )


def _service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plex: _Plex
) -> tuple[AutomationService, Path]:
    folder = tmp_path / "library" / "Unfiled"
    folder.mkdir(parents=True, exist_ok=True)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    settings = _settings(tmp_path)
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (settings, client, _Mapper(tmp_path / "library")),
    )
    monkeypatch.setattr(
        service,
        "_inventory_records",
        lambda paths, **_kwargs: [_record(Path(path)) for path in paths],
    )
    return service, folder


def _compare(service: AutomationService, *paths: Path) -> dict[str, dict[str, Any]]:
    result = service.compare_plex(
        list(paths), verify_artwork_content=False, allow_artist_aliases=False
    )
    return {Path(item["source_path"]).name: item for item in result["items"]}


def _cache(tmp_path: Path) -> dict[str, Any]:
    cache = AppPaths.from_base(tmp_path / "app").cache_dir / "plex-path-identities-v1.json"
    return dict(json.loads(cache.read_text(encoding="utf-8"))["items"])


def test_the_copy_is_not_matched_to_the_original_before_or_after_plex_scans_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _Plex()
    service, folder = _service(tmp_path, monkeypatch, plex)
    original, copy = folder / ORIGINAL, folder / COPY
    original.write_bytes(b"original")
    copy.write_bytes(b"renamed copy")
    plex.items = {"100": "/music/Unfiled/" + ORIGINAL}
    try:
        before = _compare(service, copy, original)
        assert before[COPY]["status"] == "not_in_plex"
        assert before[COPY]["rating_key"] is None
        assert before[ORIGINAL]["rating_key"] == "100"
        # Nothing binds the copy's path to the original's item in the persistent cache.
        assert all(
            entry["rating_key"] != "100"
            for entry in _cache(tmp_path).values()
            if RIGHT_QUOTE in entry["mapped_path"]
        )

        plex.items["200"] = "/music/Unfiled/" + COPY
        after = _compare(service, copy)
        assert after[COPY]["rating_key"] == "200"
        assert after[COPY]["match_strategy"] in {"exact_path", "cached_rating_key"}
        again = _compare(service, copy, original)
        assert again[COPY]["rating_key"] == "200"
        assert again[ORIGINAL]["rating_key"] == "100"
    finally:
        service.close()


def test_a_genuinely_renamed_file_still_matches_its_old_plex_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _Plex()
    service, folder = _service(tmp_path, monkeypatch, plex)
    renamed = folder / RENAMED
    renamed.write_bytes(b"renamed, the old name is gone")
    plex.items = {"300": "/music/Unfiled/" + RENAMED_OLD}
    try:
        compared = _compare(service, renamed)
    finally:
        service.close()

    assert compared[RENAMED]["rating_key"] == "300"
    assert compared[RENAMED]["status"] != "not_in_plex"


def test_the_first_lookup_after_loading_drops_cached_cross_file_mappings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "library" / "Unfiled"
    folder.mkdir(parents=True)
    (folder / ORIGINAL).write_bytes(b"original")
    (folder / COPY).write_bytes(b"renamed copy")
    (folder / RENAMED).write_bytes(b"renamed, the old name is gone")
    digest = automation_module._plex_cache_configuration_digest(
        plex_configuration_signature(_settings(tmp_path))
    )

    def entry(mapped: str, item: str, rating_key: str) -> dict[str, object]:
        return {
            "expires_at": 4_102_444_800.0,
            "configuration_digest": digest,
            "mapped_path": "/music/Unfiled/" + mapped,
            "plex_item_path": "/music/Unfiled/" + item,
            "rating_key": rating_key,
            "parent_rating_key": None,
        }

    cache = AppPaths.from_base(tmp_path / "app").cache_dir / "plex-path-identities-v1.json"
    cache.parent.mkdir(parents=True)
    cross = ("/music/Unfiled/" + COPY).casefold()
    legit = ("/music/Unfiled/" + RENAMED).casefold()
    cache.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "items": {
                    cross: entry(COPY, ORIGINAL, "100"),
                    legit: entry(RENAMED, RENAMED_OLD, "300"),
                },
            }
        ),
        encoding="utf-8",
    )
    plex = _Plex()
    plex.items = {"100": "/music/Unfiled/" + ORIGINAL}
    service, _folder = _service(tmp_path, monkeypatch, plex)
    try:
        # Any lookup heals the whole cache, not only the requested paths.
        _compare(service, folder / ORIGINAL)
        healed = _cache(tmp_path)
        assert cross not in healed
        assert healed[legit]["rating_key"] == "300"
        assert _compare(service, folder / COPY)[COPY]["status"] == "not_in_plex"
    finally:
        service.close()


def _catalog_pages(plex: _Plex) -> int:
    return sum(
        1
        for url in plex.requests
        if urlparse(url).path.endswith("/all")
        and not {"file", "title"}.intersection(parse_qs(urlparse(url).query))
    )


def test_a_full_lookup_miss_skips_the_catalog_pass_until_plex_scans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Example: one unindexed track made every comparison page the whole catalog (60-70 s)."""

    plex = _Plex()
    service, folder = _service(tmp_path, monkeypatch, plex)
    missing = folder / "Spoon - The Underdog.mp3"
    missing.write_bytes(b"not yet indexed by Plex")
    plex.items = {"100": "/music/Unfiled/" + ORIGINAL}
    try:
        first = service.compare_plex([missing], verify_artwork_content=False)
        assert first["items"][0]["status"] == "not_in_plex"
        assert first["lookup_performance"]["catalog_miss_memo_hits"] == 0
        assert _catalog_pages(plex) == 1

        # The polls and verifications of one sync now probe the index only.
        for _ in range(3):
            again = service.compare_plex([missing], verify_artwork_content=False)
            assert again["items"][0]["status"] == "not_in_plex"
            assert again["lookup_performance"]["catalog_miss_memo_hits"] == 1
        assert _catalog_pages(plex) == 1

        # An exact path Plex indexes meanwhile is still found by the index probe.
        plex.items["200"] = "/music/Unfiled/" + missing.name
        found = service.compare_plex([missing], verify_artwork_content=False)
        assert found["items"][0]["rating_key"] == "200"
        del plex.items["200"]
        service._clear_plex_path_identity_cache()

        # Requesting a scan makes the next lookup complete again.
        service._run_plex_mutation(PlexClient.scan_directory, _NoScanClient(), "1", "/music")
        service.compare_plex([missing], verify_artwork_content=False)
        assert _catalog_pages(plex) == 2

        # A memo entry expires.
        service._run_plex_mutation(PlexClient.scan_directory, _NoScanClient(), "1", "/music")
        monkeypatch.setattr(automation_module, "_PLEX_CATALOG_MISS_SECONDS", -1.0)
        service.compare_plex([missing], verify_artwork_content=False)
        service.compare_plex([missing], verify_artwork_content=False)
        assert _catalog_pages(plex) == 4
    finally:
        service.close()


class _NoScanClient(PlexClient):
    """``scan_directory`` without a network request."""

    def __init__(self) -> None:
        pass

    def _command(self, method: str, path: str) -> None:
        return None
