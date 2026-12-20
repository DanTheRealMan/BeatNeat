"""Legacy edition pages are refreshed only as part of research for that exact release."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.unit.application.test_disc_titles import (
    DISC,
    GROUP,
    OTHER,
    RECORDING,
    RELEASE,
    _plan,
    cache_release,
    release,
)
from tests.unit.application.test_disc_titles import approved as approved
from tests.unit.application.test_research_provider_budget import _proposal

from beatneat.application.provider_runtime import TransactionalProviderCache
from beatneat.providers.http import ProviderResponseError
from beatneat.providers.musicbrainz import MusicBrainzGateway
from beatneat.providers.research_fields import ResearchFields


class _Local:
    requests_per_second = 1.0

    def __init__(self, *, name=DISC):
        self.calls = []
        self.name = name
        self.fail = False

    def request_json(self, request):
        self.calls.append(request)
        if self.fail:
            raise ProviderResponseError("Synthetic outage")
        item = release()
        item["media"][1]["title"] = self.name
        return {"release-count": 26, "releases": [item]}


def _gateway(service, local, *, enabled, base_url=None):
    return MusicBrainzGateway(
        base_url=base_url,
        cache=TransactionalProviderCache(service.session_factory),
        now=lambda: datetime.now(UTC),
        http_client=local,
        fixed_id_cache_days=180,
        research_fields=ResearchFields(disc_titles=enabled),
    )


def _legacy(service, *, release_id, offset):
    old = release()
    old.pop("title")
    old["id"] = release_id
    for medium in old["media"]:
        medium.pop("title")
    page = {"release-count": 26, "releases": [old]}
    cache_release(service, page, key=f"release-group-official-editions-page:v2:{GROUP}:{offset}")
    return page


def _lead(**changes):
    return _proposal(
        **{
            "provider_recording_id": RECORDING,
            "provider_release_id": RELEASE,
            "release_group_id": GROUP,
            "release_disc_total": 2,
            **changes,
        }
    )


def test_research_with_the_setting_off_keeps_the_old_page_shape(approved):
    service, _ = approved
    local = _Local()
    gateway = _gateway(service, local, enabled=False)
    page = gateway._official_edition_page(GROUP, 0, is_cancelled=None)
    item = page["releases"][0]
    assert set(item) == {"id", "country", "date", "media"}
    assert set(item["media"][0]) == {"position", "track-count", "tracks"}
    assert len(local.calls) == 1


@pytest.mark.parametrize("name", [DISC, None])
def test_repeat_research_reloads_only_the_exact_legacy_page_once(approved, name):
    from beatneat.application.disc_titles import refresh_researched_disc_title

    service, _ = approved
    local = _Local(name=name)
    first = _legacy(service, release_id=OTHER, offset=0)
    _legacy(service, release_id=RELEASE, offset=25)
    # Even a derived editions cache hit must not keep reusing the incomplete page.
    cache_release(service, {"editions": []}, key=f"release-group-editions:v2:{GROUP}")
    assert _plan(approved).status == "incomplete"
    gateway = _gateway(service, local, enabled=True)
    assert gateway.release_group_editions(GROUP) == ()
    assert not local.calls

    def live():
        return False

    lead = _lead()
    runner_up = _lead(provider_release_id=OTHER, rank=2)
    for _ in range(2):
        refresh_researched_disc_title(gateway, (lead, runner_up), is_cancelled=live)
    assert gateway._official_edition_page(GROUP, 0, is_cancelled=None) == first
    (request,) = local.calls
    assert request.is_cancelled is live
    query = parse_qs(urlsplit(request.url).query)
    assert query["offset"] == ["25"] and query["release-group"] == [GROUP]
    plan = _plan(approved)
    assert plan.title == name
    assert plan.status == ("ready" if name else "untitled")


def test_refresh_keeps_the_saved_track_list_when_the_edition_has_moved(approved):
    from beatneat.application.disc_titles import refresh_researched_disc_title

    class Moved(_Local):
        def request_json(self, request):
            answer = super().request_json(request)
            answer["releases"][0]["id"] = OTHER
            return answer

    service, _ = approved
    old = _legacy(service, release_id=RELEASE, offset=0)
    local = Moved()
    gateway = _gateway(service, local, enabled=True)
    refresh_researched_disc_title(gateway, (_lead(),), is_cancelled=None)
    assert gateway._official_edition_page(GROUP, 0, is_cancelled=None) == old
    assert len(local.calls) == 1
    assert _plan(approved).status == "incomplete"


@pytest.mark.parametrize("index,offset", [(0, 20), (6, 30)])
def test_mirror_refreshes_only_the_matching_slice_of_a_public_page(approved, index, offset):
    from beatneat.application.disc_titles import refresh_researched_disc_title

    service, _ = approved
    old = _legacy(service, release_id=RELEASE, offset=25)
    old["releases"][:0] = [{"id": OTHER}] * index
    old["release-count"] = 25 + len(old["releases"])
    cache_release(service, old, key=f"release-group-official-editions-page:v2:{GROUP}:25")
    local = _Local()
    mirror = _gateway(service, local, enabled=True, base_url="https://mirror.invalid/ws/2")
    for _ in range(2):
        refresh_researched_disc_title(mirror, (_lead(),), is_cancelled=None)
    (request,) = local.calls
    assert urlsplit(request.url).hostname == "mirror.invalid"
    query = parse_qs(urlsplit(request.url).query)
    assert query["offset"] == [str(offset)] and query["limit"] == ["10"]
    assert _plan(approved).title == DISC
    public = _gateway(service, local, enabled=False)
    assert public._official_edition_page(GROUP, 25, is_cancelled=None) == old


def test_no_bulk_refresh_or_change_to_identification_on_refresh_failure(approved):
    from beatneat.application.disc_titles import refresh_researched_disc_title

    service, _ = approved
    local = _Local()
    current = _gateway(service, local, enabled=True)
    disabled = _gateway(service, local, enabled=False)
    lead = _lead()
    refresh_researched_disc_title(current, (lead,), is_cancelled=None)
    old = _legacy(service, release_id=RELEASE, offset=0)
    refresh_researched_disc_title(disabled, (lead,), is_cancelled=None)
    refresh_researched_disc_title(current, (lead,), is_cancelled=lambda: True)
    for ignored in ((), (_lead(provider_release_id=OTHER),), (_lead(release_disc_total=1),)):
        refresh_researched_disc_title(current, ignored, is_cancelled=None)
    assert not local.calls
    local.fail = True
    refresh_researched_disc_title(current, (lead,), is_cancelled=None)
    assert len(local.calls) == 1
    assert current._official_edition_page(GROUP, 0, is_cancelled=None) == old
