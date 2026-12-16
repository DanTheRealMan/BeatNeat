"""0.7.72 (part B): a store-graphic hold holds the whole track; old covers after an album
change are flagged.

The policy: a hold holds the whole track, and album changes that keep an old compilation cover
are flagged.

* ``full_auto_store_graphic_cover`` ``hold``: a track whose best cover is a store graphic is held
  with nothing written (outcome ``store_graphic_cover_held``), decided before Full Auto's own
  approval (one discovery, reused by the cover step); a reviewer's approval is kept;
  ``hold_cover`` is 0.7.71's ``hold`` (the tags written, the cover held);
* a later pass with a reviewer's cover (``artwork_choices``, a cover decision,
  ``artwork.cover_only``) proceeds;
* ``full_auto_store_graphic_album_change`` ``flag`` (default): an album change whose file keeps
  its previous album's cover because of the store-graphic setting is flagged ``artwork_stale``;
  ``report`` keeps 0.7.71's warning only.

Synthetic UAT sandbox, fake discovery and temporary databases only.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import select
from tests.unit.automation.test_v0719_stale_album_cover import _approve_single
from tests.unit.automation.test_v0771_logic_settings import _StoreGraphicArtwork

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import (
    STORE_GRAPHIC_ACTIONS,
    STORE_GRAPHIC_HOLD_OUTCOME,
    AutomationService,
    _store_graphic_action,
)
from beatneat.config import UserSettings
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import USER_SETTINGS_KEY

_SINGLE = "Heartbreak Hotel"


class _Discovery(_StoreGraphicArtwork):
    """The 0.7.71 store-graphic fake, counting its discoveries; it can also fail."""

    def __init__(self, *, marked: bool = True, fail: bool = False) -> None:
        super().__init__(marked=marked)
        self.fail = fail
        self.discovered = 0

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        self.discovered += 1
        if self.fail:
            raise RuntimeError("The store is unavailable.")
        return super().discover(release_id, **kwargs)


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0772b")


def _png_file(path: Path, color: str) -> tuple[Path, bytes]:
    buffer = BytesIO()
    Image.new("RGB", (600, 600), color).save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path, buffer.getvalue()


def _path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        return Path(inventory.path)


def _state(service: AutomationService, path: Path) -> tuple[str, Any]:
    """The track's Review state and its latest Review decision."""

    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        latest = IdentificationReviewRepository(session).get_latest_decision(path)
        return str(inventory.review_state), latest


def _full_auto_approves_itself(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    """Full Auto's own (automatic) approval: the evidence gates are not this part's subject.

    ``loop``: the selection returns the unapproved row and the pass approves it (the automatic
    route); ``selection``: the selection approves it itself (the proven-release routes).
    """

    def selection(source: Path) -> tuple[Any, bool]:
        item = service._review_queue_item(source)
        assert item is not None
        if route == "selection" and item.review_state != "approved":
            service.approve(source, item.top_candidate_id, decision_origin="full_auto")
            item = service._review_queue_item(source)
            assert item is not None
        # The seed's proposal asks for human review; this route's evidence agrees.
        return replace(item, reason="High-confidence evidence agrees with the filename."), False

    monkeypatch.setattr(service, "_full_auto_review_selection", selection)


def _run(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    artwork: object,
    *,
    artwork_choices: dict[str, dict[str, Any]] | None = None,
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
    plex: list[list[str]] = []
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(
        service,
        "_automatic_plex_after_apply",
        lambda paths, *_a, **_k: plex.append([str(path) for path in paths]),
    )
    original_after_full_auto = service._automatic_plex_after_full_auto

    def after_full_auto(**kwargs: Any) -> Any:
        plex.append([str(path) for path in [*kwargs["stable_paths"], *kwargs["renamed_paths"]]])
        return original_after_full_auto(**kwargs)

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", after_full_auto)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    path = _path(service)
    options: dict[str, Any] = (
        {} if artwork_choices is None else {"artwork_choices": artwork_choices}
    )
    preview = service.preview_full_auto([path], **options)
    events: list[dict[str, Any]] = []
    result = service.execute_full_auto(
        [path],
        confirmation_id=str(preview["confirmation_id"]),
        event_callback=events.append,
        **options,
    )
    return {
        "preview": preview,
        "result": result,
        "item": result["items"][0],
        "events": events,
        "plex": [path for lane in plex for path in lane],
    }


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else cover.data


def _tags(path: Path) -> tuple[Any, ...]:
    metadata = inspect_media(path).metadata
    return (metadata.title, metadata.artists, metadata.album, metadata.date, metadata.genre)


# --- "Hold should hold the whole track" -------------------------------------------------------


@pytest.mark.parametrize("route", ["loop", "selection"])
def test_hold_holds_the_whole_track_before_full_autos_own_approval(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    before = seeded.source_path.read_bytes()
    artwork = _Discovery()
    service = AutomationService.open(seeded.app_paths)
    try:
        _full_auto_approves_itself(service, monkeypatch, route)
        run = _run(service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="hold")
        review_state, latest = _state(service, seeded.source_path)
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["outcome"] == STORE_GRAPHIC_HOLD_OUTCOME == "store_graphic_cover_held", item
    # Nothing written: no tag, name, cover or Plex step.
    assert seeded.source_path.read_bytes() == before
    assert item["metadata_operation_id"] is None and item["filename_operation_id"] is None
    assert item["artwork_operation_ids"] == [] and item["applied"] is False
    assert "target_path" not in item and str(seeded.source_path) not in run["plex"]
    # Full Auto's own approval was never made: the row waits in Review.
    assert item["approved"] is False
    assert review_state == "required" and latest is None
    assert item["recovery_classification"]["approval"] == "not_made"
    assert item["store_graphic_hold_approval"] == "not_made"
    # Attention, the artwork retry list, the values it would have written.
    assert item["requires_attention"] is True
    assert item["artwork_retry_paths"] == [str(seeded.source_path)]
    assert item["artwork_store_graphic"] == "held"
    assert item["artwork_store_graphic_provider"] == "itunes"
    assert item["current"]["album"] == "Synthetic Source Album"
    assert item["proposed"]["album"] == "Synthetic Verified Album"
    assert item["proposed"]["not_written"]["album"] == "Synthetic Verified Album"
    assert item["proposed"]["not_written"]["title"] == "Synthetic Verified Title"
    assert any("whole track is held" in warning for warning in item["warnings"])
    # One discovery: the gate's.
    assert artwork.discovered == 1 and artwork.fetched == []
    # Counted per action, per outcome and as attention.
    assert result["store_graphic_cover_counts"] == {"held": 1}
    assert result["store_graphic_cover_held_count"] == 1
    assert result["store_graphic_cover_held_paths"] == [str(seeded.source_path)]
    assert result["attention_count"] == 1 and result["approved_count"] == 0
    assert result["artwork_retry_paths"] == [str(seeded.source_path)]
    held_events = [event for event in run["events"] if event["event"] == "artwork_store_graphic"]
    assert [(event["action"], event["outcome"]) for event in held_events] == [
        ("held", "store_graphic_cover_held")
    ]
    assert any(
        event["event"] == "track_deferred" and event["outcome"] == "store_graphic_cover_held"
        for event in run["events"]
    )
    batch = next(event for event in run["events"] if event["event"] == "batch_completed")
    assert batch["store_graphic_cover_held_count"] == 1


def test_a_reviewers_approval_is_kept_and_nothing_is_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_single(service, seeded.source_path)  # a reviewed album change: "Can't Get Enough"
        run = _run(service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover="hold")
        review_state, latest = _state(service, seeded.source_path)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "store_graphic_cover_held", item
    assert seeded.source_path.read_bytes() == before
    assert item["metadata_operation_id"] is None
    # The reviewer's approval stands; it was never removed.
    assert review_state == "approved" and latest is not None and latest.origin == "manual"
    assert item["approved"] is True
    assert item["recovery_classification"]["approval"] == "kept"
    assert item["proposed"]["not_written"]["album"] == "Can't Get Enough"
    assert any("existing approval stands" in warning for warning in item["warnings"])
    # Kept for Review: never settled as "Verified correct as is" or kept as is.
    assert run["result"]["verified_as_is_count"] == 0
    assert run["result"]["kept_source_version_count"] == 0


def test_an_earlier_automatic_approval_is_not_refreshed_and_stands(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier pass's automatic approval that this pass would refresh (the proven-release
    replay) stays as it was: the gate refuses the refresh, and nothing is written."""

    before = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        # Outside a pass there is no gate: an earlier pass's approval.
        service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
        _state_before, earlier = _state(service, seeded.source_path)

        def refresh(source: Path) -> tuple[Any, bool]:
            item = service._review_queue_item(source)
            assert item is not None
            service.approve(
                source, item.top_candidate_id, lock_title=True, decision_origin="full_auto"
            )
            return service._review_queue_item(source), False

        monkeypatch.setattr(service, "_full_auto_review_selection", refresh)
        run = _run(service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover="hold")
        review_state, latest = _state(service, seeded.source_path)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "store_graphic_cover_held", item
    assert seeded.source_path.read_bytes() == before
    assert item["recovery_classification"]["approval"] == "kept"
    # No new decision: the refresh was never recorded, the earlier approval stands.
    assert earlier is not None and latest is not None and latest.id == earlier.id
    assert review_state == "approved"


def test_a_cover_that_is_not_a_store_graphic_is_written_with_one_discovery(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _Discovery(marked=False)
    service = AutomationService.open(seeded.app_paths)
    try:
        _full_auto_approves_itself(service, monkeypatch, "loop")
        run = _run(service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="hold")
        _review_state, latest = _state(service, Path(run["item"]["target_path"]))
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["artwork_embedded"] is True, item
    assert "artwork_store_graphic" not in item
    # The cover step reused the gate's discovery: no second download.
    assert artwork.discovered == 1 and len(artwork.fetched) == 1
    assert latest is not None and latest.origin == "full_auto"
    assert run["result"]["store_graphic_cover_held_count"] == 0


def test_a_failed_discovery_is_reported_by_the_cover_step_once(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _Discovery(fail=True)
    service = AutomationService.open(seeded.app_paths)
    try:
        _full_auto_approves_itself(service, monkeypatch, "loop")
        run = _run(service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="hold")
    finally:
        service.close()

    item = run["item"]
    # As without the gate: the tags are written and the artwork waits for a retry.
    assert item["outcome"] == "applied" and item["metadata_operation_id"], item
    assert item["artwork_retry_required"] is True
    assert any("The store is unavailable" in warning for warning in item["warnings"])
    assert artwork.discovered == 1


def test_a_kept_album_with_a_cover_is_not_subject(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The identity-only route (album lock) and a kept album with a cover embed no cover, so
    the hold never applies and nothing is discovered."""

    artwork = _Discovery()
    service = AutomationService.open(seeded.app_paths)
    try:

        def identity_only(source: Path) -> tuple[Any, bool]:
            item = service._review_queue_item(source)
            assert item is not None
            if item.review_state != "approved":
                service.approve(
                    source, item.top_candidate_id, lock_album=True, decision_origin="full_auto"
                )
            return service._review_queue_item(source), True

        monkeypatch.setattr(service, "_full_auto_review_selection", identity_only)
        run = _run(service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="hold")
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied", item
    assert "artwork_store_graphic" not in item and artwork.discovered == 0


# --- 0.7.71's hold, kept as its own option ------------------------------------------------------


def test_hold_cover_writes_the_tags_and_holds_the_cover_as_0771_did(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _cover(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_single(service, seeded.source_path)
        run = _run(
            service,
            seeded,
            monkeypatch,
            _Discovery(),
            full_auto_store_graphic_cover="hold_cover",
            full_auto_store_graphic_album_change="report",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["metadata_operation_id"], item
    assert item["proposed"]["album"] == "Can't Get Enough"
    assert item["artwork_store_graphic"] == "cover_held"
    assert item["requires_attention"] is True and item["artwork_retry_required"] is True
    assert not item.get("artwork_stale")
    assert _cover(Path(item.get("target_path") or seeded.source_path)) == old
    assert run["result"]["store_graphic_cover_counts"] == {"cover_held": 1}
    assert run["result"]["store_graphic_cover_held_count"] == 0
    assert run["preview"]["preview"]["settings"]["full_auto_store_graphic_cover"] == "hold_cover"


# --- "Album changes with old compilation covers should be flagged" ------------------------------


@pytest.mark.parametrize(
    ("choice", "action"), [("keep_current", "kept_current"), ("hold_cover", "cover_held")]
)
def test_an_album_change_that_keeps_the_old_cover_is_flagged_by_default(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, choice: str, action: str
) -> None:
    old = _cover(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.get_settings()["full_auto_store_graphic_album_change"] == "flag"
        _approve_single(service, seeded.source_path)
        run = _run(service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover=choice)
    finally:
        service.close()

    item = run["item"]
    target = Path(item.get("target_path") or seeded.source_path)
    assert item["outcome"] == "applied" and item["artwork_store_graphic"] == action, item
    assert _cover(target) == old
    # Flagged as the previous album's cover, as every other route that keeps one is.
    assert item["artwork_stale"] is True
    assert item["artwork_stale_reason"] == f"store_graphic_{action}"
    assert item["requires_attention"] is True
    assert item["artwork_retry_paths"] == [str(target)]
    assert any(
        "still carries the previous album's cover" in warning
        and "instead of a store graphic" in warning
        for warning in item["warnings"]
    )
    assert run["result"]["artwork_stale_count"] == 1
    # Reporting only: the setting is not bound into the preview.
    assert "full_auto_store_graphic_album_change" not in run["preview"]["preview"]["settings"]


def test_report_keeps_0771s_warning_only(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_single(service, seeded.source_path)
        run = _run(
            service,
            seeded,
            monkeypatch,
            _Discovery(),
            full_auto_store_graphic_album_change="report",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_store_graphic"] == "kept_current"
    assert not item.get("artwork_stale") and item["requires_attention"] is False
    assert any("store graphic" in warning for warning in item["warnings"])
    assert run["result"]["artwork_stale_count"] == 0


# --- A later pass with a reviewer's cover --------------------------------------------------------


def test_a_later_pass_with_a_reviewed_cover_proceeds(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image, reviewed = _png_file(tmp_path / "the-single.png", "navy")
    service = AutomationService.open(seeded.app_paths)
    try:
        _full_auto_approves_itself(service, monkeypatch, "loop")
        held = _run(
            service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover="hold"
        )
        assert held["item"]["outcome"] == "store_graphic_cover_held"
        # The reviewer picks a cover (artwork_choices): the next pass writes the track.
        run = _run(
            service,
            seeded,
            monkeypatch,
            _Discovery(),
            artwork_choices={str(seeded.source_path): {"image_path": str(image)}},
            full_auto_store_graphic_cover="hold",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["artwork_embedded"] is True, item
    assert item["artwork_choice"] == "reviewed"
    assert "artwork_store_graphic" not in item
    embedded = _cover(Path(item["target_path"]))
    assert embedded is not None
    with Image.open(BytesIO(embedded)) as cover, Image.open(BytesIO(reviewed)) as chosen:
        assert cover.convert("RGB").getpixel((5, 5)) == chosen.convert("RGB").getpixel((5, 5))


def test_a_cover_decision_is_the_reviewers_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image, _reviewed = _png_file(tmp_path / "decided.png", "teal")
    artwork = _Discovery()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.record_reviewer_decision(
            seeded.source_path,
            kind="cover",
            note="The 1956 single's sleeve.",
            cover={"image_path": str(image)},
        )
        _full_auto_approves_itself(service, monkeypatch, "loop")
        run = _run(service, seeded, monkeypatch, artwork, full_auto_store_graphic_cover="hold")
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["artwork_embedded"] is True, item
    assert "artwork_store_graphic" not in item and artwork.discovered == 0


def test_a_cover_only_write_answers_the_hold_on_the_next_pass(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image, _reviewed = _png_file(tmp_path / "cover-only.png", "olive")
    service = AutomationService.open(seeded.app_paths)
    try:
        _full_auto_approves_itself(service, monkeypatch, "loop")
        held = _run(
            service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover="hold"
        )
        assert held["item"]["outcome"] == "store_graphic_cover_held"
        preview = service.preview_cover_only(seeded.source_path, image_path=str(image))
        service.execute_cover_only(
            seeded.source_path,
            confirmation_id=str(preview["confirmation_id"]),
            synchronize_plex=False,
        )
        written = _cover(seeded.source_path)
        run = _run(service, seeded, monkeypatch, _Discovery(), full_auto_store_graphic_cover="hold")
        review_state, latest = _state(service, Path(run["item"]["target_path"]))
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied" and item["metadata_operation_id"], item
    assert item["artwork_store_graphic"] == "kept_reviewed"
    assert _cover(Path(item["target_path"])) == written
    # The reviewer's cover is not the previous album's stale cover.
    assert not item.get("artwork_stale") and item["requires_attention"] is False
    assert run["result"]["store_graphic_cover_counts"] == {"kept_reviewed": 1}
    assert latest is not None and latest.origin == "full_auto"
    assert review_state != "required"


# --- The setting ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("choice", "has_cover", "reviewed", "action"),
    [
        ("hold", True, False, "held"),
        ("hold", False, False, "held"),
        ("hold_cover", True, False, "cover_held"),
        ("hold_cover", False, False, "cover_held"),
        ("keep_current", True, True, "kept_reviewed"),
        ("never_embed", True, True, "kept_reviewed"),
        ("hold", True, True, "kept_reviewed"),
        ("hold_cover", True, True, "kept_reviewed"),
        ("embed", True, True, "embedded"),
        ("keep_current", True, False, "kept_current"),
        ("keep_current", False, False, "embedded"),
        ("never_embed", False, False, "not_embedded"),
    ],
)
def test_the_store_graphic_actions(
    choice: str, has_cover: bool, reviewed: bool, action: str
) -> None:
    assert action in STORE_GRAPHIC_ACTIONS
    assert (
        _store_graphic_action(choice, has_current_cover=has_cover, current_cover_reviewed=reviewed)
        == action
    )


def test_the_settings_and_a_saved_0771_hold(seeded: Any) -> None:
    """A saved 0.7.71 document that stores "hold" now means the whole-track hold (as
    required); the album-change setting defaults to "flag"; invalid values are refused."""

    defaults = UserSettings()
    assert (
        defaults.full_auto_store_graphic_cover,
        defaults.full_auto_store_graphic_album_change,
    ) == ("keep_current", "flag")
    service = AutomationService.open(seeded.app_paths)
    try:
        saved = UserSettings().model_dump(mode="json")
        saved.pop("full_auto_store_graphic_album_change")
        saved["full_auto_store_graphic_cover"] = "hold"
        with service.session_factory.begin() as session:
            model = session.scalar(
                select(AppSettingModel).where(AppSettingModel.key == USER_SETTINGS_KEY)
            )
            assert model is not None
            model.value = json.dumps(saved)
        settings = service.get_settings()
        assert settings["full_auto_store_graphic_cover"] == "hold"
        assert settings["full_auto_store_graphic_album_change"] == "flag"
        updated = service.update_settings(
            {
                "full_auto_store_graphic_cover": "hold_cover",
                "full_auto_store_graphic_album_change": "report",
            }
        )
        assert updated["full_auto_store_graphic_cover"] == "hold_cover"
        assert updated["full_auto_store_graphic_album_change"] == "report"
        for field, value in (
            ("full_auto_store_graphic_cover", "hold_track"),
            ("full_auto_store_graphic_album_change", "ignore"),
        ):
            with pytest.raises(ValueError):
                service.update_settings({field: value})
    finally:
        service.close()


def test_the_preview_binds_hold_and_hold_cover_apart(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "full_auto_store_graphic_cover": "hold",
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        path = _path(service)
        preview = service.preview_full_auto([path])
        assert preview["preview"]["settings"]["full_auto_store_graphic_cover"] == "hold"
        service.update_settings({"full_auto_store_graphic_cover": "hold_cover"})
        with pytest.raises(ValueError, match=r"[Cc]onfirmation"):
            service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
        # The album-change flag reports only, so it does not change the confirmation.
        again = service.preview_full_auto([path])
        service.update_settings({"full_auto_store_graphic_album_change": "report"})
        assert service.preview_full_auto([path])["preview_id"] == again["preview_id"]
    finally:
        service.close()


def test_the_gate_is_only_armed_for_a_full_auto_pass(seeded: Any) -> None:
    """A manual approval (Review, approve_values, the API) never meets the store-graphic gate,
    and a Full Auto approval outside a pass has no gate to meet."""

    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"full_auto_store_graphic_cover": "hold"})
        assert service.approve(seeded.source_path, seeded.candidate_id)["approved"] is True
        assert hashlib.sha256(seeded.source_path.read_bytes()).hexdigest() == seeded.source_sha256
        assert service.approve(
            seeded.source_path, seeded.candidate_id, decision_origin="full_auto"
        )["approved"]
    finally:
        service.close()
