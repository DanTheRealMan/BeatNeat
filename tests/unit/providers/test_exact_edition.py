"""Exact edition queries use synthetic MusicBrainz responses only."""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.providers.http import HttpRequest, HttpResponse, JsonHttpClient, RateLimiter
from beatneat.providers.musicbrainz_tracklists import MusicBrainzTracklistGateway

RELEASE = "11111111-1111-4111-8111-111111111111"
OTHER = "33333333-3333-4333-8333-333333333333"
RECORDING = "22222222-2222-4222-8222-222222222222"
DISC = "A" * 27 + "-"
BARCODE = "012345678905"


class Transport:
    def __init__(self, **fields: object) -> None:
        self.release = {
            "id": RELEASE,
            "title": "Winter Sessions",
            "barcode": BARCODE,
            "label-info": [{"catalog-number": "XYZ-42"}],
            "media": [
                {
                    "position": 2,
                    "discs": [{"id": DISC}],
                    "tracks": [
                        {
                            "position": 3,
                            "length": 123000,
                            "title": "Lantern Song",
                            "recording": {"id": RECORDING},
                        }
                    ],
                }
            ],
            **fields,
        }
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        url = urlsplit(request.url)
        result = (
            {"count": 1, "releases": [{"id": RELEASE}]}
            if url.path == "/ws/2/release"
            else {"releases": [self.release]}
            if url.path.startswith("/ws/2/discid/")
            else self.release
        )
        return HttpResponse(200, {}, json.dumps(result).encode(), request.url)

    def gateway(self) -> MusicBrainzTracklistGateway:
        return MusicBrainzTracklistGateway(
            http_client=JsonHttpClient(
                transport=self, rate_limiter=RateLimiter(requests_per_second=1000)
            ),
            base_url="https://musicbrainz.org/ws/2",
            now=lambda: datetime(2026, 11, 23, tzinfo=UTC),
        )


@pytest.mark.parametrize(
    ("kind", "value", "path", "query"),
    [
        ("album_id", RELEASE, "/ws/2/release/" + RELEASE, None),
        ("disc_id", DISC, "/ws/2/discid/" + DISC, None),
        ("barcode", BARCODE, "/ws/2/release", f'barcode:"{BARCODE}"'),
        ("catalog_number", "XYZ-42", "/ws/2/release", 'catno:"XYZ-42"'),
    ],
)
def test_provider_resolves_each_embedded_key(
    kind: str, value: str, path: str, query: str | None
) -> None:
    transport = Transport()
    (edition,) = transport.gateway().exact_editions(kind, value)
    assert edition.release_id == RELEASE
    assert edition.tracks[0].recording_id == RECORDING
    request = urlsplit(transport.requests[0].url)
    assert (request.scheme, request.netloc, request.path) == ("https", "musicbrainz.org", path)
    if query is not None:
        assert parse_qs(request.query)["query"] == [query]
        assert len(transport.requests) == 2


@pytest.mark.parametrize(
    ("kind", "value", "modified"),
    [
        ("album_id", RELEASE, {"id": OTHER}),
        ("barcode", BARCODE, {"barcode": "999999999999"}),
        ("catalog_number", "XYZ-42", {"label-info": [{"catalog-number": "XYZ-43"}]}),
        ("disc_id", DISC, {"media": [{"discs": [{"id": "B" * 27 + "-"}], "tracks": []}]}),
    ],
)
def test_search_result_must_return_the_exact_key(
    kind: str, value: str, modified: dict[str, object]
) -> None:
    assert Transport(**modified).gateway().exact_editions(kind, value) == ()


def test_bad_local_keys_never_leave_the_machine() -> None:
    transport = Transport()
    assert transport.gateway().exact_editions("catalog_number", '" OR *:*') == ()
    assert transport.gateway().exact_editions("disc_id", "../wrong") == ()
    assert not transport.requests


def test_disc_id_does_not_return_recordings_on_another_medium() -> None:
    transport = Transport()
    first_medium = transport.release["media"][0]
    transport.release["media"].append({**first_medium, "position": 3, "discs": []})
    (edition,) = transport.gateway().exact_editions("disc_id", DISC)
    assert [track.disc for track in edition.tracks] == [2]


def test_invalid_track_position_does_not_prove_an_edition() -> None:
    transport = Transport()
    transport.release["media"][0]["tracks"][0]["position"] = True
    assert transport.gateway().exact_editions("album_id", RELEASE) == ()


def test_duplicate_track_position_does_not_prove_an_edition() -> None:
    transport = Transport()
    tracks = transport.release["media"][0]["tracks"]
    tracks.append({**tracks[0], "recording": {"id": OTHER}})
    assert transport.gateway().exact_editions("album_id", RELEASE) == ()


def test_unreasonable_provider_duration_does_not_abort_research() -> None:
    transport = Transport()
    transport.release["media"][0]["tracks"][0]["length"] = 10**400
    assert transport.gateway().exact_editions("album_id", RELEASE) == ()
