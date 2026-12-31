"""0.7.71 (part A): logic decisions made selectable, and two new defaults.

The requirement: "When a pre-1970 single has only a store graphic, Full Auto should keep
the current cover (by default) rather than embed the graphic [...]. A stale decision should not
hold the track (by default) [...]. Make sure that logic decisions have settings which are
selectable where possible."

* ``full_auto_store_graphic_cover`` (Settings > Artwork): keep_current (default), never_embed,
  embed (0.7.70), hold;
* ``reviewer_decision_stale_route`` (Settings > Library; replaces 0.7.70's
  ``reviewer_decision_stale_holds``, which every saved 0.7.70 document stores as true):
  ordinary (default), ordinary_attention, hold; ``reviewer_decision_pending_attention``;
* ``full_auto_keep_live_remix_sources``, ``full_auto_album_folder_min_tracks`` (Library) and
  ``plex_merge_sync_album_splits`` (Integrations).

Synthetic UAT sandbox, fakes and temporary databases only.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.release_policy import LIVE_SOURCE_MARKER
from beatneat.application.settings_profile import V0771A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService, _store_graphic_action
from beatneat.config import RETIRED_STALE_HOLDS_FIELD, UserSettings
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_STORE_URL = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/aa/bb/cc/source.jpg/600x600bb.jpg"


def _png(color: str, size: int = 64) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


_GRAPHIC = _png("orange")


class _StoreGraphicArtwork:
    """Offers one Apple image marked as a store graphic (0.7.70 mark_store_graphics)."""

    def __init__(self, *, marked: bool = True) -> None:
        self.marked = marked
        self.fetched: list[str] = []

    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        image = CoverArtImage(
            image_id=4242,
            image_url=_STORE_URL,
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
            provider_key="itunes",
            provider_name="Apple iTunes",
        )
        return ArtworkDiscovery(
            release=None,
            candidates=(
                ArtworkCandidate(
                    image=image,
                    thumbnail=None,
                    non_original="store_graphic" if self.marked else None,
                ),
            ),
            context_id=str(kwargs["context_id"]),
        )

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        assert candidate in discovery.candidates
        self.fetched.append(candidate.image.image_url)
        return ArtworkImageBytes(
            url=candidate.image.image_url,
            content_type="image/png",
            data=_GRAPHIC,
            width=64,
            height=64,
            final_url=candidate.image.image_url,
        )


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771")
    assert read_media_embedded_front_cover(seeded.source_path) is not None
    return seeded


def _full_auto(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    artwork: object,
    **settings: Any,
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            **settings,
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    path = _current_path(service)
    preview = service.preview_full_auto([path])
    events: list[dict[str, Any]] = []
    result = service.execute_full_auto(
        [path], confirmation_id=str(preview["confirmation_id"]), event_callback=events.append
    )
    return {"preview": preview, "result": result, "item": result["items"][0], "events": events}


def _current_path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        return Path(inventory.path)


def _approve_the_single(service: AutomationService, seeded: Any) -> None:
    """A reviewed album change (the 1956 single), so Full Auto chooses a cover for it."""

    service.approve_values(
        seeded.source_path,
        album="Heartbreak Hotel",
        evidence_note="The 1956 single; the compilation was a later appearance.",
    )


def _cover(item: dict[str, Any], seeded: Any) -> bytes | None:
    target = Path(item.get("target_path") or seeded.source_path)
    cover = read_media_embedded_front_cover(target)
    return None if cover is None else cover.data


# --- A pre-1970 single's store graphic ------------------------------------------------------------


def test_by_default_full_auto_keeps_the_current_cover_instead_of_a_store_graphic(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    artwork = _StoreGraphicArtwork()
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.get_settings()["full_auto_store_graphic_cover"] == "keep_current"
        _approve_the_single(service, seeded)
        # 0.7.72 flags the kept cover of an album change by default
        # (full_auto_store_graphic_album_change, test_v0772b_store_graphic_hold.py); "report"
        # keeps 0.7.71's behaviour, which this test pins.
        run = _full_auto(
            service, seeded, monkeypatch, artwork, full_auto_store_graphic_album_change="report"
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied", item
    assert item["proposed"]["album"] == "Heartbreak Hotel"
    assert item["artwork_store_graphic"] == "kept_current"
    assert item["artwork_store_graphic_provider"] == "itunes"
    assert item["artwork_embedded"] is False and artwork.fetched == []
    assert _cover(item, seeded) == old.data
    # Kept on purpose: not the previous album's stale cover, not an attention item.
    assert not item.get("artwork_stale") and item["requires_attention"] is False
    assert any("store graphic" in warning for warning in item["warnings"])
    assert run["result"]["store_graphic_cover_counts"] == {"kept_current": 1}
    assert any(
        event["event"] == "artwork_store_graphic" and event["action"] == "kept_current"
        for event in run["events"]
    )
    # The default is not bound, so every other confirmation ID is unchanged.
    assert "full_auto_store_graphic_cover" not in run["preview"]["preview"]["settings"]


def test_embed_writes_the_store_graphic_as_0770_did(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _StoreGraphicArtwork()
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_the_single(service, seeded)
        run = _full_auto(
            service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="embed"
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_store_graphic"] == "embedded" and item["artwork_embedded"] is True
    assert artwork.fetched == [_STORE_URL]
    cover = _cover(item, seeded)
    assert cover is not None
    with Image.open(BytesIO(cover)) as embedded:
        assert embedded.convert("RGB").getpixel((5, 5)) == (255, 165, 0)
    assert run["result"]["store_graphic_cover_counts"] == {"embedded": 1}
    assert run["preview"]["preview"]["settings"]["full_auto_store_graphic_cover"] == "embed"


def test_hold_leaves_the_cover_for_a_reviewer_and_writes_the_tags(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.7.71's "hold" is 0.7.72's "hold_cover"; "hold" now holds the whole track
    (test_v0772b_store_graphic_hold.py)."""

    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_the_single(service, seeded)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            _StoreGraphicArtwork(),
            full_auto_store_graphic_cover="hold_cover",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["metadata_operation_id"]
    assert item["artwork_store_graphic"] == "cover_held"
    assert item["requires_attention"] is True and item["artwork_retry_required"] is True
    assert _cover(item, seeded) == old.data
    assert run["result"]["store_graphic_cover_counts"] == {"cover_held": 1}
    assert run["result"]["artwork_retry_required_count"] == 1


def test_never_embed_keeps_a_current_cover_and_an_unmarked_cover_is_embedded(
    seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_the_single(service, seeded)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            _StoreGraphicArtwork(),
            full_auto_store_graphic_cover="never_embed",
        )
    finally:
        service.close()
    assert run["item"]["artwork_store_graphic"] == "kept_current"
    assert _cover(run["item"], seeded) == old.data

    # A cover that is not a store graphic is the 0.7.70 route whatever the setting.
    unmarked = _StoreGraphicArtwork(marked=False)
    again = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771-unmarked")
    service = AutomationService.open(again.app_paths)
    try:
        _approve_the_single(service, again)
        plain = _full_auto(
            service, again, monkeypatch, unmarked, full_auto_store_graphic_cover="never_embed"
        )
    finally:
        service.close()
    assert "artwork_store_graphic" not in plain["item"]
    assert plain["item"]["artwork_embedded"] is True
    assert plain["result"]["store_graphic_cover_counts"] == {}


def test_a_changed_choice_after_the_preview_refuses_its_confirmation(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_the_single(service, seeded)
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        path = _current_path(service)
        preview = service.preview_full_auto([path])
        service.update_settings({"full_auto_store_graphic_cover": "embed"})
        with pytest.raises(ValueError, match=r"[Cc]onfirmation"):
            service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    finally:
        service.close()


@pytest.mark.parametrize(
    ("choice", "has_cover", "action"),
    [
        ("keep_current", True, "kept_current"),
        ("keep_current", False, "embedded"),
        ("never_embed", True, "kept_current"),
        ("never_embed", False, "not_embedded"),
        ("embed", True, "embedded"),
        ("embed", False, "embedded"),
        ("hold", True, "held"),
        ("hold", False, "held"),
    ],
)
def test_the_store_graphic_actions(choice: str, has_cover: bool, action: str) -> None:
    assert _store_graphic_action(choice, has_current_cover=has_cover) == action


# --- Stale reviewer decisions no longer hold by default -------------------------------------------


def _saved_0770_document(**overrides: Any) -> str:
    """The settings document 0.7.70 saved: every field, the stale-holds default among them."""

    values = UserSettings().model_dump(mode="json")
    for field in V0771A_PROFILE_FIELDS:
        values.pop(field)
    values[RETIRED_STALE_HOLDS_FIELD] = True
    values.update(overrides)
    return json.dumps(values)


def _store_settings_document(service: AutomationService, document: str) -> None:
    with service.session_factory.begin() as session:
        model = session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == USER_SETTINGS_KEY)
        )
        if model is None:
            session.add(AppSettingModel(key=USER_SETTINGS_KEY, value=document))
        else:
            model.value = document


def test_a_saved_0770_document_takes_the_new_default(seeded: Any) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _store_settings_document(service, _saved_0770_document(scan_batch_size=250))
        settings = service.get_settings()
        assert settings["reviewer_decision_stale_route"] == "ordinary"
        assert RETIRED_STALE_HOLDS_FIELD not in settings
        assert settings["scan_batch_size"] == 250
        # The next save writes the new field and drops the retired one.
        service.update_settings({"scan_batch_size": 300})
        with service.session_factory() as session:
            stored = json.loads(
                session.scalar(
                    select(AppSettingModel.value).where(AppSettingModel.key == USER_SETTINGS_KEY)
                )
                or "{}"
            )
            assert UserSettingsRepository(session).load().reviewer_decision_stale_route == (
                "ordinary"
            )
        assert stored["reviewer_decision_stale_route"] == "ordinary"
        assert RETIRED_STALE_HOLDS_FIELD not in stored
        # The old name is refused by settings.update, naming its replacement.
        with pytest.raises(ValueError, match="reviewer_decision_stale_route"):
            service.update_settings({RETIRED_STALE_HOLDS_FIELD: True})
    finally:
        service.close()


def _keep_then_change_the_tags(service: AutomationService, seeded: Any) -> None:
    service.keep_reviewed(seeded.source_path, note="The tags are right.")
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.album = "Changed Elsewhere"


def test_a_stale_decision_lets_the_track_take_the_ordinary_route_by_default(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        # A saved 0.7.70 document with stale-holds true.
        _store_settings_document(service, _saved_0770_document())
        _keep_then_change_the_tags(service, seeded)
        run = _full_auto(service, seeded, monkeypatch, _StoreGraphicArtwork(marked=False))
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] != "reviewer_decision_stale", item
    decision = item["reviewer_decision"]
    assert decision["action"] in {"recorded_stale", "stale"}
    assert (decision["stale_route"], decision["stale_reason"]) == ("ordinary", "tags_changed")
    assert any("no longer fits" in warning for warning in item["warnings"])
    assert run["result"]["reviewer_decision_stale_count"] == 0
    assert run["result"]["reviewer_decision_stale_not_held_count"] == 1


@pytest.mark.parametrize(
    ("route", "held", "attention"),
    [("ordinary_attention", False, True), ("hold", True, True)],
)
def test_the_stale_route_is_selectable(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, route: str, held: bool, attention: bool
) -> None:
    before = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        _keep_then_change_the_tags(service, seeded)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            _StoreGraphicArtwork(marked=False),
            reviewer_decision_stale_route=route,
        )
    finally:
        service.close()

    item = run["item"]
    assert (item["outcome"] == "reviewer_decision_stale") is held, item
    assert item["requires_attention"] is attention
    assert item["reviewer_decision"]["stale_route"] == route
    if held:
        assert seeded.source_path.read_bytes() == before
        assert run["result"]["reviewer_decision_stale_count"] == 1
    else:
        assert run["result"]["reviewer_decision_stale_not_held_count"] == 1


@pytest.mark.parametrize("attention", [False, True])
def test_a_pending_decision_can_be_an_attention_item(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, attention: bool
) -> None:
    other_release = "11111111-2222-4333-8444-555555555555"
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.current_identification_run_id = None
        recorded = service.record_reviewer_decision(
            seeded.source_path, kind="candidate", note="My own lookup.", release_id=other_release
        )
        assert recorded["materialized"]["action"] == "pending"
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            _StoreGraphicArtwork(marked=False),
            reviewer_decision_pending_attention=attention,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "reviewer_decision_pending", item
    assert item["requires_attention"] is attention
    assert run["result"]["reviewer_decision_pending_count"] == 1


# --- Settling held tracks ------------------------------------------------------------------------


class _Sessions:
    def __call__(self) -> Any:
        return nullcontext(object())

    def begin(self) -> Any:
        return nullcontext(object())


def _settle_live_source(monkeypatch: pytest.MonkeyPatch, **settings: Any) -> str | None:
    candidate = SimpleNamespace(
        id="candidate",
        title="Soup",
        artist="Blind Melon",
        album="Soup",
        original_release_date="1995",
        release_date=None,
        query_summary=LIVE_SOURCE_MARKER,
    )
    monkeypatch.setattr(
        automation_module,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(
            list_current_candidates=lambda _source, limit: [candidate],
            keep_unresolved_candidates=lambda targets, *, reason, origin: 1,
        ),
    )
    service: Any = SimpleNamespace(
        session_factory=_Sessions(), _settings=lambda: UserSettings(**settings)
    )
    record = SimpleNamespace(title="Soup", artist="Blind Melon", album="Woodstock 94", date="1994")
    return AutomationService._full_auto_settle_hold(service, Path("Soup.mp3"), record)


def test_a_live_or_remix_source_stays_in_review_when_the_setting_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _settle_live_source(monkeypatch) == "kept_source_version"
    assert _settle_live_source(monkeypatch, full_auto_keep_live_remix_sources=False) is None


@pytest.mark.parametrize(("minimum", "eligible"), [(2, True), (3, False)])
def test_the_album_folder_size_of_verified_as_is_is_selectable(
    monkeypatch: pytest.MonkeyPatch, minimum: int, eligible: bool
) -> None:
    def row(name: str) -> Any:
        return SimpleNamespace(
            path=f"Album/{name}",
            status="ok",
            album="Two Songs",
            album_artist="Some Act",
            artist="Some Act",
        )

    rows = [row("01.mp3"), row("02.mp3")]
    monkeypatch.setattr(
        automation_module,
        "InventoryRepository",
        lambda _session: SimpleNamespace(list_by_directory=lambda _folder: rows),
    )
    service: Any = SimpleNamespace(
        session_factory=_Sessions(),
        _settings=lambda: UserSettings(full_auto_album_folder_min_tracks=minimum),
    )
    source = Path("Album/01.mp3")

    found = AutomationService._full_auto_local_grouping_paths(service, [source], {source: rows[0]})

    assert (source in found) is eligible
    assert UserSettings().full_auto_album_folder_min_tracks == 3


# --- A Plex sync's own album splits --------------------------------------------------------------


class _Tracker:
    def __init__(self) -> None:
        self.total = 0
        self.messages: list[str] = []

    def emit(self, _stage: str, message: str) -> None:
        self.messages.append(message)

    def advance(self, _stage: str, message: str) -> None:
        self.messages.append(message)


class _Repair:
    def __init__(self) -> None:
        self.same_folder_merge: list[bool] = []
        self.cohorts = 0

    def same_folder_splits(self, _tracks: Any, **options: Any) -> dict[str, Any]:
        self.same_folder_merge.append(bool(options.get("merge", True)))
        return {"merged": [], "remaining": []}

    def exact_cohort(self, **_options: Any) -> dict[str, Any]:
        self.cohorts += 1
        return {"status": "skipped", "reason": "wider"}


@pytest.mark.parametrize("merge", [True, False])
def test_a_syncs_split_merges_follow_the_setting(merge: bool) -> None:
    repair = _Repair()
    failed: list[dict[str, str]] = []
    AutomationService._repair_plex_album_splits(
        repair,  # type: ignore[arg-type]
        {"items": []},
        reparented=set(),
        pre_edit_parents=set(),
        watermark=None,
        tracker=_Tracker(),  # type: ignore[arg-type]
        failed_items=failed,
        merge=merge,
    )
    assert repair.same_folder_merge == [merge]

    group = {
        "identity": {"artist_rating_key": "7", "album": "Buddha"},
        "parent_rating_keys": ("11", "12"),
        "items": [
            {
                "rating_key": "101",
                "artwork_rating_key": "11",
                "plex_path": "/music/a.mp3",
                "source_path": "a.mp3",
            }
        ],
    }
    service: Any = SimpleNamespace(
        _plex_album_consolidation_groups=lambda _verification: [group],
        _plex_album_consolidation_skip=AutomationService._plex_album_consolidation_skip,
    )
    tracker = _Tracker()
    result = AutomationService._consolidate_plex_album_parents(
        service,
        object(),  # type: ignore[arg-type]
        {"items": []},
        is_cancelled=None,
        tracker=tracker,  # type: ignore[arg-type]
        failed_items=failed,
        repair=repair,  # type: ignore[arg-type]
        merge=merge,
    )
    assert repair.cohorts == (1 if merge else 0)
    if not merge:
        (skipped,) = result[3]
        assert "merge splits during Plex sync is off" in skipped["message"]


def test_a_plex_sync_preview_binds_the_split_merge_choice_only_when_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0769_plex_scan_activity import _artist_service

    service, _plex, paths, albums = _artist_service(tmp_path / "on", monkeypatch)
    try:
        default = service.preview_plex_sync(paths, scan_roots=albums, scan_required=True)
    finally:
        service.close()
    service, _plex, paths, albums = _artist_service(
        tmp_path / "off", monkeypatch, plex_merge_sync_album_splits=False
    )
    try:
        off = service.preview_plex_sync(paths, scan_roots=albums, scan_required=True)
    finally:
        service.close()

    # Bound only when off (the confirmation digest covers the scope), so every other
    # confirmation ID is unchanged.
    assert "merge_album_splits" not in default["preview"]
    assert off["preview"]["merge_album_splits"] is False


def test_an_undo_still_stands_when_its_stale_decision_takes_the_ordinary_route(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ordinary route never re-applies an undone decision: the manual Review decision of the
    undone write still protects the track (manual_decision_protected)."""

    release = "87654321-4321-4321-8321-cba987654321"  # the synthetic research's release
    service = AutomationService.open(seeded.app_paths)
    try:
        service.record_reviewer_decision(
            seeded.source_path, kind="candidate", note="Reviewed.", release_id=release
        )
        written = _full_auto(service, seeded, monkeypatch, _StoreGraphicArtwork(marked=False))
        assert written["item"]["outcome"] == "applied"
        service.undo_review_apply(str(written["item"]["metadata_operation_id"]))
        path = _current_path(service)
        undone = path.read_bytes()

        again = _full_auto(service, seeded, monkeypatch, _StoreGraphicArtwork(marked=False))
    finally:
        service.close()

    item = again["item"]
    assert item["outcome"] == "manual_release_review", item
    assert item["reviewer_decision"]["stale_route"] == "ordinary"
    assert item["reviewer_decision"]["stale_reason"] == "written_values_changed"
    assert path.read_bytes() == undone
    assert inspect_media(path).metadata.title == "Synthetic Source"
