"""The post-write Plex steps of the batch writers when Plex is busy (0.7.58).

Example (read-only): the release-id repair's duplicate-album check took a median
189 s per 256-file batch (62 checked batches) and answered "Plex server is unavailable." on 3 of
65; an artist-name batch's post-write Plex sync failed the same way. Plex was rescanning: one
exact-path track query costs Plex a scan of every media part (about 4 s then) and ran past the
10 s timeout. Now the reads are retried with bounded backoff, an album folder is one query, the
artists' albums come from their own listings instead of the 30,562-album catalog, and a step
that still fails names exactly the batch's files and the operation that covers them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from tests.unit.automation.test_v0744_plex_album_duplicates import (
    FakeAlbumPlex,
    Mapper,
    _library,
)
from tests.unit.automation.test_v0750_release_identity import _written_library

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexReadRetry,
    PlexReadRetryPolicy,
    PlexUnavailableError,
)
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_post_write import unavailable_cause
from beatneat.automation.service import AutomationService, plex_read_retry
from beatneat.config import UserSettings


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_album_catalog_cache()


def _no_wait_retry(attempts: int = 4) -> PlexReadRetry:
    return PlexReadRetry(PlexReadRetryPolicy(attempts=attempts), sleep=lambda _seconds: None)


def test_artist_groups_match_the_catalog_audit_for_those_artists(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    settings, client, mapper = service._configured_plex()
    try:
        audit = service.audit_plex_album_duplicates(
            artist_rating_keys=["100", "110", "300", "400"], details=True, limit=500
        )
        catalog_requests = len(plex.requests)
        urls: list[str] = []
        transport = client._transport

        def recording(method: str, url: str, *args: Any) -> bytes:
            urls.append(url)
            return transport(method, url, *args)

        client._transport = recording  # type: ignore[method-assign]
        fresh = service._plex_album_duplicates().artist_groups(
            client, mapper, settings, ["100", "110", "300", "400"], limit=500
        )
    finally:
        service.close()

    assert catalog_requests > 0
    assert [item["group_id"] for item in fresh["items"]] == [
        item["group_id"] for item in audit["items"]
    ]
    for ours, theirs in zip(fresh["items"], audit["items"], strict=True):
        assert {key: value for key, value in ours.items() if key != "catalog_status"} == {
            key: value
            for key, value in theirs.items()
            if key not in {"catalog_status", "same_identity_artists"}
        }
    # One section listing filtered by each artist, never the library's whole album catalog.
    listings = [url for url in urls if "/library/sections/1/all" in url]
    assert len(listings) == 4
    assert all("artist.id=" in url and "type=9" in url for url in listings)
    assert fresh["artists_read"] == 4


class _TrackPlex(FakeAlbumPlex):
    """The 0.7.44 fake with Plex's substring ``file=`` filter for tracks (``type=10``) and an
    optional run of unanswered requests."""

    def __init__(self, *, unanswered: int = 0) -> None:
        super().__init__()
        self.unanswered = unanswered
        self.file_queries: list[str] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        if self.unanswered > 0:
            self.unanswered -= 1
            raise PlexUnavailableError(
                "Plex server is unavailable (no response within 10 s).", cause="timeout"
            )
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if parsed.path == "/library/sections/1/all" and query.get("type") == ["10"]:
            wanted = query["file"][0].casefold()
            self.file_queries.append(query["file"][0])
            keys = [k for k, track in self.tracks.items() if wanted in track["file"].casefold()]
            self.requests.append((method, parsed.path, dict(headers)))
            return self._container([self._track_item(key) for key in keys])
        return super().__call__(method, url, headers, _t, _m)


def _plex_for(
    service: AutomationService, library: Path, files: dict[str, Path], plex: _TrackPlex
) -> PlexClient:
    plex.album("501", "900", "MP3 Cleaner UAT", "Synthetic Verified Album")
    plex.album("502", "900", "MP3 Cleaner UAT", "Synthetic Verified Album")
    for key, album, path in (("1", "501", files["set"]), ("2", "502", files["ok"])):
        relative = PurePosixPath(*path.relative_to(library).parts).as_posix()
        plex.track(key, album, "/music/" + relative)
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex, read_retry=_no_wait_retry())
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return client


def _repair(service: AutomationService, files: dict[str, Path]) -> dict[str, Any]:
    paths = [files["set"], files["remove"]]
    preview = service.preview_release_id_repair(paths=paths)
    return service.execute_release_id_repair(
        confirmation_id=preview["confirmation_id"], paths=paths
    )


def test_a_busy_plex_is_retried_and_the_check_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, files = _written_library(tmp_path, monkeypatch, "busy")
    plex = _TrackPlex()
    _plex_for(service, seeded.media_directory, files, plex)
    try:
        plex.unanswered = 2
        result = _repair(service, files)
    finally:
        service.close()

    check = result["plex_album_groups"]
    assert result["file_count"] >= 1
    assert check["status"] == "checked"
    assert check["albums_source"] == "artist_listings"
    assert check["plex_reads"]["recovered_reads"] >= 1
    assert check["plex_reads"]["unavailable_causes"] == {"timeout": 2}
    assert check["plex_reads"]["failed_reads"] == 0
    assert set(check["performance"]) >= {"track_lookup_seconds", "album_groups_seconds"}
    assert check["elapsed_seconds"] >= 0


def test_a_plex_that_stays_busy_names_the_batchs_files_and_what_covers_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, files = _written_library(tmp_path, monkeypatch, "down")
    plex = _TrackPlex()
    _plex_for(service, seeded.media_directory, files, plex)
    try:
        plex.unanswered = 10_000
        result = _repair(service, files)
    finally:
        service.close()

    check = result["plex_album_groups"]
    # The write itself is complete; only the informational check did not run.
    assert result["status"] == "completed" and result["file_count"] >= 1
    assert check["status"] == "unavailable"
    assert check["cause"] == "timeout"
    assert check["attempts"] == 4
    assert check["reason"].startswith("Plex server is unavailable (no response within 10 s).")
    assert sorted(check["files"]) == sorted(str(item["target"]) for item in result["files"])
    assert check["file_count"] == result["file_count"]
    assert check["retry"]["operation"] == "plex.album_duplicates.audit"
    assert check["next_action"] == "plex.album_duplicates.audit"
    assert "When Plex answers" in check["note"]
    assert check["groups"] == [] and check["mergeable_group_ids"] == []
    assert check["plex_reads"]["failed_reads"] >= 1


def test_the_service_gives_each_operation_a_retry_from_the_settings() -> None:
    retry = plex_read_retry(UserSettings(plex_read_retry_attempts=3, plex_read_retry_seconds=45))
    assert retry is not None
    assert (retry.policy.attempts, retry.policy.window_seconds) == (3, 45.0)
    assert plex_read_retry(UserSettings(plex_read_retry_attempts=1)) is None
    assert plex_read_retry(UserSettings(plex_read_retry_seconds=0)) is None
    assert plex_read_retry(UserSettings()) is not plex_read_retry(UserSettings())


def test_a_wrapped_unavailability_is_still_recognised() -> None:
    inner = PlexUnavailableError(
        "Plex server is unavailable (connection reset).", cause="connection_reset"
    )
    try:
        try:
            raise inner
        except PlexUnavailableError as exc:
            raise ValueError(str(exc)) from exc
    except ValueError as wrapped:
        assert unavailable_cause(wrapped) is inner
    assert unavailable_cause(ValueError("other")) is None


# -- the artist-name unification's post-write Plex sync ------------------------------------------


def test_a_failed_post_write_sync_names_its_files_and_its_exact_retry(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0746_artist_names import _library as artist_library

    service, library, _plex = artist_library(tmp_path, plex_enabled=True)
    calls: list[tuple[str, list[str], dict[str, Any]]] = []

    def preview_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(("preview", [str(path) for path in paths], kwargs))
        return {"confirmation_id": "sync-confirmation"}

    def failing_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(("execute", [str(path) for path in paths], kwargs))
        try:
            raise PlexUnavailableError(
                "Plex server is unavailable (no response within 10 s). Gave up after 4 "
                "attempt(s) over 47 s.",
                cause="timeout",
                attempts=4,
            )
        except PlexUnavailableError as exc:
            raise ValueError(str(exc)) from exc

    service.preview_plex_sync = preview_sync  # type: ignore[method-assign,assignment]
    service.execute_plex_sync = failing_sync  # type: ignore[method-assign,assignment]
    identities = ["k:acdc", "k:eagles"]
    try:
        preview = service.preview_artist_name_unify(
            identity_ids=identities, merge_plex_artists=False
        )
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"],
            identity_ids=identities,
            merge_plex_artists=False,
        )
        sync = result["plex_sync"]
        original = dict(calls[1][2])
        calls.clear()
        # The retry runs exactly the same sync again, for exactly the same files.
        retry = sync["retry"]
        service.invoke(retry["operation"], retry["preview_arguments"])
        service.execute_plex_sync = lambda paths, **kwargs: (  # type: ignore[method-assign,assignment,misc]
            calls.append(("execute", [str(path) for path in paths], kwargs))
            or {"status": "accepted"}
        )
        service.invoke(
            retry["then"], {**retry["arguments"], "confirmation_id": "sync-confirmation"}
        )
    finally:
        service.close()

    targets = sorted(str(item["target"]) for item in result["files"])
    assert result["status"] == "attention"
    assert sync["status"] == "unavailable"
    assert sync["cause"] == "timeout" and sync["attempts"] == 4
    assert sync["media_apply_retained"] is True
    assert sorted(sync["files"]) == targets and sync["file_count"] == len(targets)
    assert sync["retry"]["operation"] == "plex.sync.preview"
    assert sync["retry"]["then"] == "plex.sync.execute"
    arguments = sync["retry"]["arguments"]
    assert sorted(arguments["paths"]) == targets
    assert retry["preview_arguments"] == {k: v for k, v in arguments.items() if k != "fields"}
    # 0.7.59: every Plex field by default (artist_unify_plex_sync_all_fields).
    assert arguments["fields"] == ["album", "album_artist", "artist", "artwork", "date", "title"]
    assert arguments["scan_required"] is original["scan_required"]
    assert [Path(root) for root in arguments.get("scan_roots", [])] == (
        original["scan_roots"] or []
    )
    (preview_call, execute_call) = calls
    assert preview_call[0] == "preview" and sorted(preview_call[1]) == targets
    assert preview_call[2]["scan_required"] is original["scan_required"]
    assert execute_call[2]["allowed_fields"] == original["allowed_fields"]
    assert execute_call[2]["scan_roots"] == original["scan_roots"] or (
        original["scan_roots"] is None and "scan_roots" not in execute_call[2]
    )
    assert library.exists()


def test_plex_sync_refuses_unknown_fields_and_malformed_scan_roots(tmp_path: Path) -> None:
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        with pytest.raises(ValueError, match="fields names Plex fields"):
            service.invoke(
                "plex.sync.execute",
                {"paths": [str(tmp_path / "a.mp3")], "confirmation_id": "c", "fields": ["genre"]},
            )
        with pytest.raises(ValueError, match="at least one folder"):
            service.invoke(
                "plex.sync.preview", {"paths": [str(tmp_path / "a.mp3")], "scan_roots": []}
            )
        with pytest.raises(ValueError, match="scan_required"):
            service.invoke(
                "plex.sync.preview", {"paths": [str(tmp_path / "a.mp3")], "scan_required": "yes"}
            )
    finally:
        service.close()


# -- an artist's albums: the catalog's, compilations and live albums included -------------------


class _HubPlex(FakeAlbumPlex):
    """Plex's artist ``/children`` lists only the artist's "Albums" hub: compilations and live
    albums are filed under other hubs (in one library: 1,044 of 1,259 albums for 100 artists)."""

    hidden_from_children: frozenset[str] = frozenset({"202", "203"})

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        parts = parsed.path.split("/")
        if parsed.path.endswith("/children") and parts[3] not in self.albums:
            keys = [
                key
                for key, album in self.albums.items()
                if album["parentRatingKey"] == parts[3] and key not in self.hidden_from_children
            ]
            return self._container([self._album_item(key) for key in keys])
        return super().__call__(method, url, headers, _t, _m)


def test_the_consolidation_plan_holds_every_container_the_audit_listed(tmp_path: Path) -> None:
    service, plex, library = _library(tmp_path)
    hub = _HubPlex()
    hub.albums, hub.tracks = plex.albums, plex.tracks
    settings, client, mapper = service._configured_plex()
    client._transport = hub  # type: ignore[method-assign]
    try:
        audit = service.audit_plex_album_duplicates(artist_rating_keys=["100"], details=True)
        preview = service.preview_plex_album_consolidation(["100:revolver"])
        hub_reply = hub("GET", "http://127.0.0.1:32400/library/metadata/100/children", {}, 0, 0)
        children = {
            item["ratingKey"] for item in json.loads(hub_reply)["MediaContainer"]["Metadata"]
        }
    finally:
        service.close()

    (listed,) = [item for item in audit["items"] if item["group_id"] == "100:revolver"]
    assert {c["rating_key"] for c in listed["containers"]} == {"201", "202", "203"}
    # /children alone would have planned the group without two of its three containers.
    assert {"202", "203"}.isdisjoint(children)
    (planned,) = preview["groups"]
    assert planned["primary"]["rating_key"] == "201"
    assert [item["rating_key"] for item in planned["duplicates"]] == ["202", "203"]
    del settings, mapper, library


def test_an_artist_listing_plex_did_not_filter_fails_closed() -> None:
    class Unfiltered:
        def __call__(
            self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
        ) -> bytes:
            items = [
                {"ratingKey": "1", "parentRatingKey": "7", "title": "A", "type": "album"},
                {"ratingKey": "2", "parentRatingKey": "8", "title": "B", "type": "album"},
            ]
            return json.dumps({"MediaContainer": {"Metadata": items}}).encode()

    client = PlexClient("http://127.0.0.1:32400", transport=Unfiltered())

    with pytest.raises(PlexIntegrationError, match="did not filter"):
        client.list_albums_of_artist("1", "7")
