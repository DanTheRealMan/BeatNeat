"""Exercise the Lidarr v1 metadata and root-folder contracts with a fake requester."""

from collections.abc import Mapping, Sequence

import pytest

from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_lidarr import read_lidarr_tag_settings

_METADATA_CONFIG = "/api/v1/config/metadataprovider"
_ROOT_FOLDERS = "/api/v1/rootfolder"


class FakeRequester:
    def __init__(self, responses: Sequence[HttpResponse | Exception]) -> None:
        self.responses = iter(responses)
        self.paths: list[str] = []

    def send(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        query: Mapping[str, str] | None = None,
        document: object = None,
    ) -> HttpResponse:
        assert method == "GET"
        assert headers == {"Accept": "application/json", "X-Api-Key": "test-key"}
        assert query is None
        assert document is None
        self.paths.append(path)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def _json(body: bytes) -> HttpResponse:
    return HttpResponse(200, {"content-type": "application/json"}, body)


@pytest.mark.parametrize("mode", ("no", "newFiles", "allFiles", "sync"))
def test_returns_exact_mode_and_valid_server_paths(mode: str) -> None:
    metadata = f'{{"writeAudioTags": "{mode}", "scrubAudioTags": true, "embedCoverArt": false}}'
    requester = FakeRequester(
        (
            _json(metadata.encode()),
            _json(
                rb'[{"path": "/media/music", "unmappedFolders": [{"path": "/unused"}]},'
                rb'{"path": "M:\\Music"}, {"path": "\\\\share\\collection\\Albums"},'
                rb'{"path": "/media/music"}]'
            ),
        )
    )

    result = read_lidarr_tag_settings(requester, "test-key")

    assert requester.paths == [_METADATA_CONFIG, _ROOT_FOLDERS]
    assert result.status == "known"
    assert result.mode == mode
    assert result.roots == ("/media/music", r"M:\Music", r"\\share\collection\Albums")
    assert result.scrub_audio_tags is True
    assert result.embed_cover_art is False
    assert "/media/music" not in repr(result)


@pytest.mark.parametrize(
    "body",
    (
        b'{"writeAudioTags": "futureMode"}',
        b'{"writeAudioTags": true}',
        b'{"writeAudioTags": "sync", "writeAudioTags": "no"}',
        b"{}",
        b"[]",
        b"\xff",
    ),
)
def test_unrecognized_metadata_mode_is_unknown_without_requesting_roots(body: bytes) -> None:
    requester = FakeRequester((_json(body),))

    result = read_lidarr_tag_settings(requester, "test-key")

    assert requester.paths == [_METADATA_CONFIG]
    assert result.status == "unknown"
    assert result.mode is None
    assert result.roots == ()


@pytest.mark.parametrize(
    "body",
    (
        b'{"path": "/media/music"}',
        b'[{"path": "/media/music"}, {"path": "relative"}]',
        b'[{"path": "/media/../other"}]',
        b'[{"path": "https://example.invalid/music"}]',
        rb'[{"path": "M:\\music\\..\\outside"}]',
        rb'[{"path": "\\\\?\\GLOBALROOT\\device"}]',
        rb'[{"path": "\\\\share\\..\\outside"}]',
        b'[{"path": "/music", "path": "/other"}]',
        rb'[{"path": "/media/\u0000/music"}]',
        b'[{"path": 42}]',
    ),
)
def test_malformed_root_loses_the_entire_overlap_evidence(body: bytes) -> None:
    requester = FakeRequester((_json(b'{"writeAudioTags": "sync"}'), _json(body)))

    result = read_lidarr_tag_settings(requester, "test-key")

    assert result.status == "unknown"
    assert result.mode is None
    assert result.roots == ()


def test_empty_root_list_is_known_and_optional_flags_require_bools() -> None:
    requester = FakeRequester(
        (_json(b'{"writeAudioTags": "no", "scrubAudioTags": "false"}'), _json(b"[]"))
    )

    result = read_lidarr_tag_settings(requester, "test-key")

    assert result.status == "known"
    assert result.mode == "no"
    assert result.roots == ()
    assert result.scrub_audio_tags is None
    assert result.embed_cover_art is None


def test_non_successful_response_cannot_supply_mode_or_roots() -> None:
    requester = FakeRequester(
        (
            _json(b'{"writeAudioTags": "sync"}'),
            HttpResponse(403, {}, b'[{"path": "/private/rejected"}]'),
        )
    )

    result = read_lidarr_tag_settings(requester, "test-key")

    assert result.status == "unavailable"
    assert result.mode is None
    assert result.roots == ()
    assert "rejected" not in repr(result)


def test_missing_credential_skips_network() -> None:
    requester = FakeRequester(())

    result = read_lidarr_tag_settings(requester, " ")

    assert requester.paths == []
    assert result.status == "unavailable"


@pytest.mark.parametrize("failed_path", (_METADATA_CONFIG, _ROOT_FOLDERS))
def test_request_error_never_exposes_server_details(
    failed_path: str, caplog: pytest.LogCaptureFixture
) -> None:
    responses: list[HttpResponse | Exception] = []
    if failed_path == _ROOT_FOLDERS:
        responses.append(_json(b'{"writeAudioTags": "sync"}'))
    responses.append(MediaServerRequestError("Refused test-key at /private/rejected", status=503))
    requester = FakeRequester(responses)

    result = read_lidarr_tag_settings(requester, "test-key")

    assert requester.paths[-1] == failed_path
    assert result.status == "unavailable"
    assert result.mode is None
    assert result.roots == ()
    assert "test-key" not in repr(result) + caplog.text
    assert "/private/rejected" not in repr(result) + caplog.text
