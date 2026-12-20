"""Only a person's research refreshes an old page, after identifying the leading release."""

import json
from contextlib import closing
from dataclasses import replace

import pytest
from sqlalchemy import select
from tests.unit.application.test_sort_name_plan import ACT, ALBUM, ARTIST, SORT, seed_sorts
from tests.unit.providers.test_musicbrainz import RoutingTransport, _gateway, _release_json
from tests.unit.providers.test_sort_name_evidence import _credit

from beatneat.application import uat_seed
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.sort_names import plan_sort_names
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, ProviderResultModel
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.musicbrainz import MusicBrainzSearchHit
from beatneat.providers.research_fields import ResearchFields

OTHER = "12345678-1234-4234-9234-123456789ef0"
TITLE = "Synthetic Verified Title"


class _Pages(RoutingTransport):
    def __init__(self):
        page = _release_json(2, credit=[_credit(ARTIST, SORT, ACT)])
        page.update(id=uat_seed._RELEASE_ID, title=ALBUM)
        page["release-group"]["title"] = ALBUM
        super().__init__([page], [])

    def send(self, request):
        response = super().send(request)
        payload = json.loads(response.body)
        payload.update(title=TITLE, length=3000, **{"artist-credit": [_credit(ARTIST, SORT, ACT)]})
        return replace(response, body=json.dumps(payload).encode())


class _Leads(uat_seed._SyntheticAcoustId):
    def lookup(self, **kwargs):
        result = super().lookup(**kwargs)
        match = replace(result.matches[0], recording_ids=(uat_seed._RECORDING_ID, OTHER))
        return replace(result, matches=(match,))


class _Research:
    """Only the recording page and search lead are needed. No extra catalog calls."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.opened = []

    def recording(self, recording_id, **kwargs):
        self.opened.append(recording_id)
        return self.gateway.recording(recording_id, **kwargs)

    def refresh_sort_name_page(self, *args, **kwargs):
        return self.gateway.refresh_sort_name_page(*args, **kwargs)

    def search_recordings(self, **kwargs):
        return (
            MusicBrainzSearchHit(
                uat_seed._RECORDING_ID, TITLE, ARTIST, 3000, 1.0, uat_seed._FIXED_TIME, False
            ),
        )


@pytest.mark.parametrize("deep", [False, True])
@pytest.mark.parametrize("mode", ["explicit", "offline", "automatic"])
def test_rank_before_refresh_and_do_not_lose_a_saved_page_offline(
    tmp_path, monkeypatch, deep, mode
):
    seeded = seed_sorts(tmp_path, monkeypatch, complete=True)
    transport = _Pages()
    gateway, cache = _gateway(tmp_path, transport, "saved")
    with closing(cache), closing(AutomationService.open(seeded.app_paths)) as service:
        saved_page = gateway.recording(uat_seed._RECORDING_ID)
        gateway.recording(OTHER)
        assert len(transport.requests) == 2
        gateway._research_fields = ResearchFields(sort_names=True)
        research = _Research(gateway)
        service.update_settings({"fill_missing_sort_names": True})

        if mode == "offline":

            def unavailable(*args, **kwargs):
                raise ProviderHttpError("offline", status=None, retryable=True)

            monkeypatch.setattr(gateway, "_recording_lookup", unavailable)
        options = dict(
            session_factory=service.session_factory,
            musicbrainz=research,
            now=lambda: uat_seed._FIXED_TIME.replace(month=6),
            high_confidence_threshold=1.0,
        )
        if deep:
            processor = DeepResearchService(**options)
            factory_name = "create_deep_research_service"
        else:
            processor = IdentificationService(acoustid=_Leads(), **options)
            factory_name = "create_identification_service"
        monkeypatch.setattr(service_module, factory_name, lambda *_: processor)
        if mode == "automatic":
            outcome = processor.identify(seeded.source_path)
            assert outcome.disposition in {"review_required", "current_metadata"}
            run_id = outcome.run_id
        else:
            result = service.identify([seeded.source_path], deep=deep, complete_deferred=False)
            item = result["items"][0]
            assert item["disposition"] in {"review_required", "current_metadata"}, item
            run_id = item["run_id"]
        if not deep:
            assert set(research.opened) == {uat_seed._RECORDING_ID, OTHER}
        with service.session_factory() as session:
            proposal = session.scalar(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.identification_run_id == run_id,
                    IdentificationCandidateModel.rank == 1,
                )
            )
            assert proposal.provider_release_id == uat_seed._RELEASE_ID
            assert proposal.provider_recording_id == uat_seed._RECORDING_ID
            plan = plan_sort_names(
                session,
                proposal.id,
                seeded.source_path,
                artist=ARTIST,
                album_artist=ARTIST,
                album=ALBUM,
            )
            assert plan.values.artist_sort == SORT
            if mode == "explicit":
                assert plan.values.album_artist_sort == SORT
                assert len(transport.requests) == 3
                assert uat_seed._RECORDING_ID in transport.requests[-1].url
            else:
                assert plan.values.album_artist_sort is None
                assert len(transport.requests) == 2
                assert gateway.cached_recording(uat_seed._RECORDING_ID) == replace(
                    saved_page, from_cache=True
                )
            if mode == "offline":
                assert plan.album_artist_reason == "MusicBrainz couldn't be reached."
                assert plan.needs_research
            raw = session.scalar(
                select(ProviderResultModel.payload).where(
                    ProviderResultModel.identification_run_id == run_id,
                    ProviderResultModel.external_id == uat_seed._RECORDING_ID,
                    ProviderResultModel.result_kind == "recording",
                )
            )
            assert "artist_identities" not in json.loads(raw)["releases"][0]
