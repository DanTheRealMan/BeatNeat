"""Cover selection is a permission to propose a picture, never to substitute another."""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0721_artwork_scope import _arguments, _discovery, album
from tests.unit.automation.test_v0782_full_auto_plan import (
    OTHER_RELEASE,
    RELEASE,
    enable,
    plan_then_execute,
    retag,
    seed,
)
from tests.unit.automation.test_v08xk_mixed_covers import MAIN, _key, library

from beatneat.application.settings_profile import (
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.providers.coverartarchive import CoverArtRelease

__all__ = ["album", "library"]


def test_profile_preserves_the_current_mode_and_existing_locks() -> None:
    profiles = SettingsProfileService()
    defaults = UserSettings()
    assert defaults.artwork_selection == "ranked"
    assert defaults.artwork_replacement == "higher_confidence"
    chosen = UserSettings(
        artwork_selection="high_confidence",
        artwork_replacement="better_quality",
        field_policy_cover="never_change",
    )
    profile = profiles.portable_document(chosen)
    assert profile["schema"].endswith("v119")
    assert profiles.preview_document(profile, defaults).settings == chosen
    profile["schema"] = "mp3-cleaner-settings-profile-v117"
    for field in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del profile["settings"][field]
    assert profiles.preview_document(profile, chosen).settings == chosen


def test_manual_embed_through_activity_and_undo(album: Any) -> None:
    service, seeded, _ = album
    before = seeded.source_path.read_bytes()
    service.invoke("settings.update", {"changes": {"artwork_selection": "manual"}})
    preview = service.invoke("artwork.embed.preview", _arguments(seeded, scope="exact"))
    assert preview["selection_reason"] == "manual"
    candidate = service._current_candidate(seeded.source_path, seeded.candidate_id)
    assert preview["release_id"] == (candidate.provider_release_id or seeded.candidate_id)
    result = service.invoke(
        "artwork.embed.execute",
        _arguments(seeded, scope="exact", confirmation_id=preview["confirmation_id"]),
    )
    expected = {key: preview[key] for key in ("selection_reason", "release_id", "payload_sha256")}
    operation = result["operation_id"]
    undo = service.undo_artwork(operation)
    assert seeded.source_path.read_bytes() == before
    for operation_id in (operation, undo["operation_id"]):
        events = ArtworkTransactionEventStore(service.session_factory).list_events(operation_id)
        provenance = events[-1].payload["artwork_provenance"]
        assert {key: provenance[key] for key in expected} == expected
        with service.session_factory() as session:
            steps = ActivityRepository(session).journal_steps([("artwork", operation_id)])
            assert any(step.cover == expected for step in steps)


def test_changing_the_policy_invalidates_an_exact_plan(album: Any) -> None:
    service, seeded, _ = album
    before = seeded.source_path.read_bytes()
    preview = service.invoke("artwork.embed.preview", _arguments(seeded, scope="exact"))
    service.update_settings({"artwork_selection": "manual"})
    with pytest.raises(ValueError, match=r"preview|Preview"):
        service.invoke(
            "artwork.embed.execute",
            _arguments(seeded, scope="exact", confirmation_id=preview["confirmation_id"]),
        )
    assert seeded.source_path.read_bytes() == before


@pytest.mark.parametrize("mode", ["manual", "high_confidence"])
def test_majority_is_not_release_evidence(library: Any, mode: str) -> None:
    service, _ = library
    service.update_settings({"artwork_selection": mode})
    preview = service.preview_mixed_covers(keys=[_key()])
    assert preview["albums"][0]["needs_choice"]
    assert not preview["tracks_checked"]
    confirmed = service.preview_mixed_covers(
        keys=[_key()], choices={_key(): hashlib.sha256(MAIN).hexdigest()}
    )
    assert confirmed["tracks_checked"] == 1
    assert confirmed["albums"][0]["selection_reason"] == "manual"
    release = confirmed["albums"][0]["release_id"]
    assert release == "album:" + hashlib.sha256(_key().encode()).hexdigest()
    result = service.execute_mixed_covers(
        confirmation_id=confirmed["confirmation_id"], synchronize_plex=False
    )
    (operation,) = result["undo"]["operation_ids"]
    event = ArtworkTransactionEventStore(service.session_factory).list_events(operation)[-1]
    assert event.payload["artwork_provenance"]["release_id"] == release
    service.undo_artwork(operation)


def test_manual_plan_and_execute_do_not_choose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(tmp_path, "manual-cover")
    try:
        enable(service, seeded, monkeypatch)
        service.update_settings({"artwork_selection": "manual"})
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: pytest.fail("automatic discovery")
        )
        preview = service.preview_full_auto([seeded.source_path])
        assert "Use only pictures you choose" in preview["warning"]
        plan, result = plan_then_execute(service, [seeded.source_path])
        assert plan["items"][0]["cover"]["action"] == "review"
        assert result["items"][0]["artwork_review_required"]
    finally:
        service.close()


@pytest.mark.parametrize("reason", ["missing", "better_quality", "higher_confidence"])
def test_confident_cover_is_bound_before_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    seeded, service = seed(tmp_path, "auto-cover", candidate__release_confidence_score=0.99)
    try:
        enable(service, seeded, monkeypatch)
        from mutagen.id3 import APIC, ID3
        from sqlalchemy import update
        from tests.unit.automation.test_v0790a_kept_row_covers import _picture

        from beatneat.db.models import InventoryRecordModel

        path = seeded.source_path
        tags = ID3(path)
        tags.delall("APIC")
        if reason == "better_quality":
            tags.add(APIC(encoding=3, mime="image/png", type=3, data=_picture(400)))
        tags.save(path)
        retag(service, path)
        with service.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel).values(artwork_count=int(reason == "better_quality"))
            )
        discovery = _discovery(seeded.candidate_id)
        (front,) = discovery.candidates
        front = replace(
            front, thumbnail=replace(front.thumbnail, width=800, height=800, data=_picture(800))
        )
        discovery = replace(discovery, candidates=(front,))
        if reason == "higher_confidence":
            url = "https://is1-ssl.mzstatic.com/image/a.jpg"
            prior = replace(
                front,
                image=replace(front.image, provider_key="itunes", image_url=url),
                thumbnail=replace(
                    front.thumbnail, data=_picture(800, variant=1), url=url, final_url=url
                ),
            )
            monkeypatch.setattr(
                "tests.unit.automation.test_v0782_full_auto_plan._NoArtwork.fetch_full_resolution",
                lambda *_a, **_k: prior.thumbnail,
                raising=False,
            )
            plan = service._build_artwork_plan(
                path,
                seeded.candidate_id,
                image_id=prior.image.image_id,
                provider_key="itunes",
                scope_paths=(path,),
                discovery=replace(discovery, candidates=(prior,)),
                automatic=True,
            )
            service._execute_confirmed_artwork_plan(plan, synchronize_plex=False)
        service.update_settings(
            {
                "artwork_selection": "high_confidence",
                "artwork_replacement": "better_quality"
                if reason == "better_quality"
                else "higher_confidence",
            }
        )
        release = CoverArtRelease(RELEASE, (front.image,), datetime.now(UTC), False)
        discovery = replace(discovery, release=release)
        service._remember_artwork_discovery(path, seeded.candidate_id, discovery)
        monkeypatch.setattr(
            "tests.unit.automation.test_v0782_full_auto_plan._NoArtwork.fetch_full_resolution",
            lambda *_a, **_k: front.thumbnail,
            raising=False,
        )
        events: list[dict[str, Any]] = []
        preview = service.preview_full_auto([path], event_callback=events.append)
        assert "verified front cover" in preview["warning"]
        progress = [event for event in events if event["event"] == "cover_preview"]
        assert progress and progress[-1]["completed"] == progress[-1]["total"] == 1
        assert "eta_seconds" in progress[-1]
        bound = preview["preview"]["automatic_covers"][str(path)]
        assert bound["release_id"] == RELEASE
        assert bound["selection_reason"] == reason
        if reason == "higher_confidence":
            # The same file name and picture do not establish who chose the
            # cover on a different recording.
            record = service._current_candidate(path, seeded.candidate_id)
            with pytest.raises(ValueError, match="Choose the cover"):
                service._automatic_cover_reason(
                    path,
                    service._settings(),
                    replace(record, id="another-recording"),
                    discovery,
                    front,
                    front.thumbnail.data,
                )
        assert bound["payload_sha256"] == hashlib.sha256(front.thumbnail.data).hexdigest()
        wrong = replace(release, release_id=OTHER_RELEASE)
        service._remember_artwork_discovery(
            path, seeded.candidate_id, replace(discovery, release=wrong)
        )
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_full_auto([path], confirmation_id=preview["confirmation_id"])
        assert (
            "payload_sha256"
            not in service.preview_full_auto([path])["preview"]["automatic_covers"][str(path)]
        )
        service._remember_artwork_discovery(path, seeded.candidate_id, discovery)
        before = path.read_bytes()
        result = service.execute_full_auto(
            [path], confirmation_id=preview["confirmation_id"], event_callback=events.append
        )
        selected = next(event for event in events if event["event"] == "artwork_selected")
        assert (
            selected["reason"]
            == {
                "missing": "Missing cover",
                "higher_confidence": "Higher-confidence match",
                "better_quality": "Better quality",
            }[reason]
        )
        row = result["items"][0]
        assert row["artwork_embedded"], row.get("warnings")
        for field in ("release_id", "selection_reason", "payload_sha256"):
            assert row["cover_selection"][field] == bound[field]
        if row.get("artwork_committed_with_metadata"):
            with service.session_factory() as session:
                steps = ActivityRepository(session).journal_steps(
                    [("file", row["metadata_operation_id"])]
                )
                assert any(step.cover == row["cover_selection"] for step in steps)
        if row.get("metadata_operation_id"):
            service.undo_review_apply(row["metadata_operation_id"])
        for operation in row["artwork_operation_ids"]:
            service.undo_artwork(operation)
        assert path.read_bytes() == before
    finally:
        service.close()


def test_replacement_needs_proof_independent_of_size() -> None:
    from tests.unit.automation.test_v0790a_kept_row_covers import _picture

    from beatneat.automation.cover_selection import replacement_reason

    old = _picture(400)
    larger = _picture(800)
    other = _picture(1200, variant=1)
    assert replacement_reason("better_quality", old, larger, weaker=False) == "better_quality"
    assert replacement_reason("better_quality", old, other, weaker=True) is None
    assert replacement_reason("better_quality", larger, old, weaker=False) is None
    assert replacement_reason("higher_confidence", old, other, weaker=False) is None
    assert replacement_reason("higher_confidence", old, larger, weaker=True) is None
    assert replacement_reason("higher_confidence", old, other, weaker=True) == "higher_confidence"


def test_exact_front_needs_a_single_approved_original() -> None:
    from beatneat.automation.cover_selection import exact_front

    discovery = _discovery("candidate")
    (front,) = discovery.candidates
    release = CoverArtRelease(RELEASE, (front.image,), datetime.now(UTC), False)
    exact = replace(discovery, release=release)
    assert exact_front(exact, RELEASE) == front
    assert exact_front(exact, OTHER_RELEASE) is None
    for changed in (
        replace(front, another_act=True),
        replace(front, non_original="store_graphic"),
        replace(front, image=replace(front.image, approved=False)),
        replace(front, image=replace(front.image, provider_key="local")),
        replace(front, image=replace(front.image, provider_key="plex")),
    ):
        assert exact_front(replace(exact, candidates=(changed,)), RELEASE) is None
    assert exact_front(replace(exact, candidates=(front, front)), RELEASE) is None


def test_pinned_cover_blocks_a_later_substitution(album: Any) -> None:
    service, seeded, _ = album
    path = seeded.source_path
    before = path.read_bytes()
    preview = service.invoke("artwork.embed.preview", _arguments(seeded, scope="exact"))
    service.record_reviewer_decision(
        path, kind="cover", note="Keep this picture.", cover={"keep_current": True}
    )
    with pytest.raises(ValueError, match="saved cover"):
        service.invoke(
            "artwork.embed.execute",
            _arguments(seeded, scope="exact", confirmation_id=preview["confirmation_id"]),
        )
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="saved cover"):
        service.invoke("artwork.embed.preview", _arguments(seeded, scope="exact"))


# Windows asyncio needs its internal socket pair even for in-process test clients.
@pytest.mark.allow_loopback
def test_cover_settings_cross_the_cli_http_and_mcp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from fastapi.testclient import TestClient
    from tests.unit.automation.test_v0790a_curation_rules_interfaces import HEADERS, TOKEN, _mcp

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.automation.service import AutomationService
    from beatneat.cli import main
    from beatneat.config import AppPaths

    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "choices.json"
    changes = {"artwork_selection": "manual", "artwork_replacement": "better_quality"}
    request.write_text(json.dumps({"changes": changes}), encoding="utf8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["artwork_selection"] == "manual"
    service = AutomationService.open(paths)
    try:
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            saved = client.get("/v1/settings", headers=HEADERS).json()
            assert all(saved[key] == value for key, value in changes.items())
            assert (
                client.patch(
                    "/v1/settings",
                    headers=HEADERS,
                    json={"changes": {"artwork_selection": "high_confidence"}},
                ).status_code
                == 200
            )
        server = create_mcp_server(service)
        assert not _mcp(
            server, "settings_update", {"changes": {"artwork_replacement": "higher_confidence"}}
        ).is_error
        assert _mcp(
            server, "settings_update", {"changes": {"artwork_selection": "largest"}}
        ).is_error
    finally:
        service.close()
    assert main(["automation", "call", "settings.get"]) == 0
    settings = json.loads(capsys.readouterr().out)
    assert settings["artwork_selection"] == "high_confidence"
    assert settings["artwork_replacement"] == "higher_confidence"
