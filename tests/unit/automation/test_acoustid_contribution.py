"""Reviewed AcoustID submissions use synthetic evidence and a fake HTTPS transport."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from sqlalchemy import text

from beatneat.application import provider_runtime
from beatneat.application.settings_profile import (
    LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS,
    MOOD_MACHINE_LOCAL_FIELDS,
    V0840_PROFILE_FIELDS,
    V0840CXI_MACHINE_LOCAL_FIELDS,
    V0840CXN_MACHINE_LOCAL_FIELDS,
    V0841CXQ_PROFILE_FIELDS,
    V0842CXY_PROFILE_FIELDS,
    V0843_PROFILE_FIELDS,
    V0844_PROFILE_FIELDS,
    V0845LV_PROFILE_FIELDS,
    V0846DW_PROFILE_FIELDS,
    V0846TP_PROFILE_FIELDS,
    V0847GT_PROFILE_FIELDS,
    V0848MS_MACHINE_LOCAL_FIELDS,
    V0849TK_PROFILE_FIELDS,
    V0850PN_PROFILE_FIELDS,
    V0851SS_PROFILE_FIELDS,
    V0852_HOME_PROFILE_FIELDS,
    V0852_TOOLS_PROFILE_FIELDS,
    V0853_PROFILE_FIELDS,
    V0854_MACHINE_LOCAL_FIELDS,
    V0854_PROFILE_FIELDS,
    V0856_PROFILE_FIELDS,
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintResult
from beatneat.automation import acoustid_contribution_operations as contributions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers import outgoing
from beatneat.providers.http import HttpRequest, HttpResponse

_NOW = datetime(2026, 11, 22, tzinfo=UTC)
_PREVIEW = "review.acoustid_contribution.preview"
_EXECUTE = "review.acoustid_contribution.execute"
_RECORDING = "12345678-1234-4234-9234-123456789abc"
_FINGERPRINT = "AQAA-synthetic-fingerprint"
_URL = "https://api.acoustid.org/v2/submit"


class _Credentials:
    def resolve(self, reference: str) -> str | None:
        return {
            "keyring:test/application": "fake-client",
            "keyring:beatneat/acoustid-user": "fake-user",
        }.get(reference)


class _Transport:
    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []
        self.response = HttpResponse(
            status=200,
            headers={},
            body=b'{"status":"ok","submissions":[{"id":42,"status":"pending"}]}',
        )

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return replace(self.response, final_url=request.url)


@pytest.fixture
def service(tmp_path, monkeypatch):
    transport = _Transport()
    monkeypatch.setattr(outgoing, "UrllibTransport", lambda **_kwargs: transport)
    monkeypatch.setattr(provider_runtime, "SecureCredentialResolver", _Credentials)
    monkeypatch.setattr(
        ChromaprintAdapter,
        "fingerprint",
        lambda _self, _path: FingerprintResult(_FINGERPRINT, 181.4),
    )
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield service, transport
    finally:
        service.close()


def _enable(service) -> None:
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        acoustid_credential_ref="keyring:test/application",
        acoustid_contributions_enabled=True,
    )
    with service.session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)


def _approved_file(
    service, path, *, origin="manual", score=0.98, fingerprint=_FINGERPRINT, competing=False
):
    path.write_bytes(b"synthetic file bytes")
    identity = path.stat()
    with service.session_factory.begin() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload=fingerprint,
            duration_seconds=181.4,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=_NOW,
        )
        reviews = IdentificationReviewRepository(session)
        proposal = CandidateProposal(
            provider="acoustid+musicbrainz",
            provider_recording_id=_RECORDING,
            provider_release_id=None,
            title="Synthetic song",
            artist="Invented artist",
            album=None,
            release_group_id=None,
            release_date=None,
            original_release_date=None,
            edition=None,
            source_url=f"https://musicbrainz.org/recording/{_RECORDING}",
            confidence_score=score,
            recording_confidence_score=score,
            rank=1,
            query_summary="Test recording evidence.",
            retrieved_at=_NOW,
            evidence=(
                EvidenceItem(
                    "AcoustID", "fingerprint", True, score, "Fingerprint match.", None, _NOW
                ),
                EvidenceItem(
                    "MusicBrainz",
                    "recording",
                    True,
                    0.7,
                    "Recording.",
                    f"https://musicbrainz.org/recording/{_RECORDING}",
                    _NOW,
                ),
            ),
        )
        proposals = (proposal,)
        if competing:
            other = replace(
                proposal,
                provider_recording_id="12345678-1234-4234-9234-123456789abd",
                rank=2,
                evidence=(replace(proposal.evidence[0], weight=0.93),),
            )
            proposals += (other,)
        candidates = reviews.replace_candidates(path, proposals, identification_run_id=run.id)
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="matched",
            summary="Test match.",
            now=_NOW,
        )
        reviews.approve_candidates(
            (ReviewDecisionTarget(path=path, candidate_id=candidates[0].id),), origin=origin
        )
    return str(path)


def test_submission_is_off_by_default(service, tmp_path):
    automation, transport = service
    with pytest.raises(ValueError, match=r"contributions.*turned off"):
        automation.invoke(_PREVIEW, {"path": str(tmp_path / "track.mp3")})
    assert not transport.requests


def test_preview_is_exact_and_submission_is_single_use(service, tmp_path, monkeypatch):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    preview = automation.invoke(_PREVIEW, {"path": path})
    second_preview = automation.invoke(_PREVIEW, {"path": path})
    assert second_preview["confirmation_id"] != preview["confirmation_id"]
    assert not transport.requests
    assert preview["destination"] == _URL
    assert preview["fields"] == {"fingerprint": _FINGERPRINT, "duration": 181, "mbid": _RECORDING}
    assert "fake-client" not in str(preview)
    assert "fake-user" not in str(preview)

    arguments = {"path": path, "confirmation_id": preview["confirmation_id"]}
    # The one-shot CLI opens a different service for the confirmation call.
    reopened = AutomationService.open(automation.paths)
    try:
        send = transport.send

        def verify_durable_intent(request):
            with reopened.session_factory() as session:
                result = (
                    session.execute(
                        text(
                            "SELECT event FROM acoustid_submission_events "
                            "WHERE confirmation_id = :id"
                        ),
                        {"id": preview["confirmation_id"]},
                    )
                    .scalars()
                    .all()
                )
                assert result == ["intent"]
            return send(request)

        monkeypatch.setattr(transport, "send", verify_durable_intent)
        outcome = reopened.invoke(_EXECUTE, arguments)
    finally:
        reopened.close()
    assert outcome["status"] == "queued"
    assert outcome["submission_id"] == 42
    with pytest.raises(ValueError, match="already"):
        automation.invoke(_EXECUTE, arguments)
    with pytest.raises(ValueError, match="already"):
        automation.invoke(
            _EXECUTE, {"path": path, "confirmation_id": second_preview["confirmation_id"]}
        )
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.method == "POST"
    assert request.url == _URL
    assert request.body is not None
    assert parse_qs(request.body.decode()) == {
        "client": ["fake-client"],
        "user": ["fake-user"],
        "fingerprint": [_FINGERPRINT],
        "duration": ["181"],
        "mbid": [_RECORDING],
    }


@pytest.mark.parametrize(("origin", "score"), [("full_auto", 0.98), ("manual", 0.82)])
def test_approval_must_be_manual_and_strong(service, tmp_path, monkeypatch, origin, score):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3", origin=origin, score=score)
    with pytest.raises(ValueError, match=r"approval|strong"):
        automation.invoke(_PREVIEW, {"path": path})
    assert not transport.requests


def test_changed_bytes_refuse_previous_preview_even_with_same_size_and_mtime(
    service,
    tmp_path,
    monkeypatch,
):
    automation, transport = service
    _enable(automation)
    source = tmp_path / "track.mp3"
    path = _approved_file(automation, source)
    preview = automation.invoke(_PREVIEW, {"path": path})
    modified = source.stat().st_mtime_ns
    source.write_bytes(b"x" * source.stat().st_size)
    os.utime(source, ns=(modified, modified))
    with pytest.raises(ValueError, match=r"changed|match"):
        automation.invoke(_EXECUTE, {"path": path, "confirmation_id": preview["confirmation_id"]})
    assert not transport.requests


def test_a_second_strong_fingerprint_recording_blocks_contribution(service, tmp_path):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3", competing=True)
    with pytest.raises(ValueError, match="unambiguous fingerprint"):
        automation.invoke(_PREVIEW, {"path": path})
    assert not transport.requests


def test_preview_checks_fingerprint_again_before_releasing_authority(
    service, tmp_path, monkeypatch
):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    monkeypatch.setattr(
        ChromaprintAdapter,
        "fingerprint",
        lambda _self, _path: FingerprintResult("AQAA-other", 181.4),
    )
    with pytest.raises(ValueError, match="original fingerprint"):
        automation.invoke(_PREVIEW, {"path": path})
    assert not transport.requests


def test_confirmation_expires_and_off_switch_blocks_an_open_preview(service, tmp_path, monkeypatch):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    now = 1_000_000
    monkeypatch.setattr(contributions, "_now_ms", lambda: now)
    preview = automation.invoke(_PREVIEW, {"path": path})
    arguments = {"path": path, "confirmation_id": preview["confirmation_id"]}
    now += 600_001
    with pytest.raises(ValueError, match="expired"):
        automation.invoke(_EXECUTE, arguments)

    preview = automation.invoke(_PREVIEW, {"path": path})
    with automation.session_factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update={"acoustid_contributions_enabled": False}))
    with pytest.raises(ValueError, match="turned off"):
        automation.invoke(_EXECUTE, {"path": path, "confirmation_id": preview["confirmation_id"]})
    assert not transport.requests


def test_withdrawn_approval_invalidates_open_preview(service, tmp_path):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    preview = automation.invoke(_PREVIEW, {"path": path})
    with automation.session_factory.begin() as session:
        assert IdentificationReviewRepository(session).withdraw_approval(Path(path))
    with pytest.raises(ValueError, match="current manual Review approval"):
        automation.invoke(_EXECUTE, {"path": path, "confirmation_id": preview["confirmation_id"]})
    assert not transport.requests


def test_missing_user_key_leaves_confirmation_unused(service, tmp_path, monkeypatch):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    preview = automation.invoke(_PREVIEW, {"path": path})
    resolver = _Credentials.resolve
    monkeypatch.setattr(
        _Credentials,
        "resolve",
        lambda self, reference: (
            None if reference.endswith("/acoustid-user") else resolver(self, reference)
        ),
    )
    arguments = {"path": path, "confirmation_id": preview["confirmation_id"]}
    with pytest.raises(ValueError, match="AcoustID user API key"):
        automation.invoke(_EXECUTE, arguments)
    assert not transport.requests
    monkeypatch.setattr(_Credentials, "resolve", resolver)
    assert automation.invoke(_EXECUTE, arguments)["status"] == "queued"


def test_contribution_setting_round_trips_without_creating_consent_for_v84(tmp_path):
    target = tmp_path / "settings.json"
    profiles = SettingsProfileService()
    profiles.export(UserSettings(acoustid_contributions_enabled=True), target)
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["schema"] == "mp3-cleaner-settings-profile-v119"
    assert profiles.preview_import(target, UserSettings()).settings.acoustid_contributions_enabled

    exported["schema"] = "mp3-cleaner-settings-profile-v84"
    for field in (
        V0840_PROFILE_FIELDS
        | V0841CXQ_PROFILE_FIELDS
        | V0842CXY_PROFILE_FIELDS
        | V0843_PROFILE_FIELDS
        | V0844_PROFILE_FIELDS
        | V0845LV_PROFILE_FIELDS
        | V0846TP_PROFILE_FIELDS
        | V0846DW_PROFILE_FIELDS
        | V0847GT_PROFILE_FIELDS
        | V0849TK_PROFILE_FIELDS
        | V0850PN_PROFILE_FIELDS
        | V0851SS_PROFILE_FIELDS
        | V0852_HOME_PROFILE_FIELDS
        | V0852_TOOLS_PROFILE_FIELDS
        | V0853_PROFILE_FIELDS
        | V0854_PROFILE_FIELDS
        | V0856_PROFILE_FIELDS
        | V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del exported["settings"][field]
    exported["preserved_on_import"] = sorted(
        set(exported["preserved_on_import"])
        - V0840CXI_MACHINE_LOCAL_FIELDS
        - V0840CXN_MACHINE_LOCAL_FIELDS
        - V0848MS_MACHINE_LOCAL_FIELDS
        - MOOD_MACHINE_LOCAL_FIELDS
        - LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(exported), encoding="utf-8")
    assert not profiles.preview_import(
        target, UserSettings()
    ).settings.acoustid_contributions_enabled


def test_contribution_rate_honors_saved_limit_between_one_shot_clients(
    service, tmp_path, monkeypatch
):
    automation, transport = service
    _enable(automation)
    with automation.session_factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update={"acoustid_requests_per_second": 1.0}))
    first = _approved_file(automation, tmp_path / "first.mp3")
    second_payload = "AQAA-other-linked-fingerprint"
    second = _approved_file(automation, tmp_path / "second.mp3", fingerprint=second_payload)
    monkeypatch.setattr(
        ChromaprintAdapter,
        "fingerprint",
        lambda _self, path: FingerprintResult(
            second_payload if path.name == "second.mp3" else _FINGERPRINT, 181.4
        ),
    )
    now = 1_000_000
    monkeypatch.setattr(contributions, "_now_ms", lambda: now)
    first_preview = automation.invoke(_PREVIEW, {"path": first})
    second_preview = automation.invoke(_PREVIEW, {"path": second})
    automation.invoke(
        _EXECUTE, {"path": first, "confirmation_id": first_preview["confirmation_id"]}
    )
    now += 500
    reopened = AutomationService.open(automation.paths)
    try:
        with pytest.raises(ValueError, match="rate limited"):
            reopened.invoke(
                _EXECUTE, {"path": second, "confirmation_id": second_preview["confirmation_id"]}
            )
    finally:
        reopened.close()
    assert len(transport.requests) == 1


def test_unknown_response_does_not_retry_or_resubmit(service, tmp_path, monkeypatch):
    automation, transport = service
    _enable(automation)
    path = _approved_file(automation, tmp_path / "track.mp3")
    preview = automation.invoke(_PREVIEW, {"path": path})
    transport.response = replace(
        transport.response,
        status=503,
        body=b'{"status":"error","error":{"code":6,"message":"fake-user"}}',
    )
    outcome = automation.invoke(
        _EXECUTE, {"path": path, "confirmation_id": preview["confirmation_id"]}
    )
    assert outcome["status"] == "unknown"
    assert "fake-user" not in str(outcome)
    with pytest.raises(ValueError, match="already"):
        automation.invoke(_PREVIEW, {"path": path})
    assert len(transport.requests) == 1


def test_contribution_preview_and_confirmation_use_installed_application(
    service, tmp_path, packaged_acoustid
):
    automation, transport = service
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    settings = UserSettings(
        online_lookup_enabled=True, acoustid_enabled=True, acoustid_contributions_enabled=True
    )
    with automation.session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    path = _approved_file(automation, tmp_path / "track.mp3")
    preview = automation.invoke(_PREVIEW, {"path": path})
    assert "built-in" in preview["authentication"].lower()
    assert not transport.requests
    arguments = {"path": path, "confirmation_id": preview["confirmation_id"]}
    packaged_acoustid.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="application API key"):
        automation.invoke(_EXECUTE, arguments)
    assert not transport.requests
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    result = automation.invoke(_EXECUTE, arguments)
    assert result["status"] == "queued"
    (request,) = transport.requests
    sent = parse_qs(request.body.decode())
    assert sent["client"] == ["A1b2C3d4E5"] and sent["user"] == ["fake-user"]
    assert "A1b2C3d4E5" not in repr((request, preview, result))
