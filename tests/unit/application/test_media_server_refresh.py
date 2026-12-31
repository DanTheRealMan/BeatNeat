from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.application.media_server_refresh import MediaServerRefresh
from beatneat.config import UserSettings
from beatneat.providers.http import HttpRequest, HttpResponse
from beatneat.providers.media_server_http import (
    MediaServerRequester,
    MediaServerRequestError,
    media_server_credential_reference,
    navidrome_password_reference,
)


class FakeRequests:
    def __init__(self, responses: dict[str, HttpResponse] | None = None) -> None:
        self.responses = responses or {}
        self.sent: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.sent.append(request)
        return self.responses.get(urlsplit(request.url).path, HttpResponse(204, {}, b""))


class FakeCredentials:
    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = values or {}
        self.lookups: list[str] = []

    def resolve(self, reference: str) -> str | None:
        self.lookups.append(reference)
        return self.values.get(reference)


def response(data: object) -> HttpResponse:
    return HttpResponse(200, {}, json.dumps(data).encode())


def server(url: str, remote_root: str = "/music") -> dict[str, object]:
    return {
        "enabled": True,
        "url": url,
        "mappings": [{"local_root": r"M:\Music", "server_root": remote_root}],
    }


def make_service(
    settings: UserSettings, credentials: FakeCredentials, traffic: FakeRequests
) -> MediaServerRefresh:
    return MediaServerRefresh(
        lambda: settings,
        credentials=credentials,
        requester=lambda url: MediaServerRequester(url, transport=traffic),
    )


def test_a_kodi_name_does_not_replace_an_immediate_recipient() -> None:
    settings = UserSettings.model_validate(
        {
            "media_server_jellyfin": server("https://jellyfin.test"),
            "media_server_kodi": [
                {**server("http://device.test"), "name": "Jellyfin", "username": "synthetic"}
            ],
        }
    )
    service = make_service(settings, FakeCredentials(), FakeRequests())
    result = service.preview_changes([(r"M:\Music\Song.mp3", "modified")])
    assert result.targets["Jellyfin"]["request_count"] == 1
    assert result.targets["Kodi (Jellyfin)"]["exact_preview"] == "media_servers.waiting.preview"


def test_off_and_unmapped_servers_use_no_credentials_or_network() -> None:
    settings = UserSettings.model_validate(
        {"media_server_jellyfin": server("https://jellyfin.test")}
    )
    credentials = FakeCredentials()
    requests = FakeRequests()
    service = make_service(settings, credentials, requests)
    result = service.refresh_changes([(r"M:\MusicArchive\Audio.mp3", "modified")])
    assert result["jellyfin"]["status"] == "unmapped"
    assert set(result) == {"jellyfin"}
    assert credentials.lookups == []
    assert requests.sent == []


def test_post_write_notifies_each_service_with_exact_mapped_paths() -> None:
    fin = "https://jellyfin.test/jellyfin"
    emby = "https://emby.test"
    settings = UserSettings.model_validate(
        {"media_server_jellyfin": server(fin), "media_server_emby": server(emby, r"N:\Music")}
    )
    credentials = FakeCredentials(
        {
            media_server_credential_reference("jellyfin", fin): "secret-fin",
            media_server_credential_reference("emby", emby): "secret-emby",
        }
    )
    requests = FakeRequests()
    service = make_service(settings, credentials, requests)
    result = service.refresh_changes(
        [
            (r"M:\Music\Artist\Old.mp3", "deleted"),
            (r"M:\Music\Artist\New.mp3", "created"),
            (r"M:\Music\Artist\New.mp3", "created"),
        ]
    )
    assert result == {
        "jellyfin": {"status": "accepted", "requested": 2},
        "emby": {"status": "accepted", "requested": 2},
    }
    assert "secret" not in str(result)
    payloads = {
        urlsplit(item.url).hostname: json.loads(item.body or b"null") for item in requests.sent
    }
    assert payloads["jellyfin.test"]["Updates"] == [
        {"Path": "/music/Artist/Old.mp3", "UpdateType": "Deleted"},
        {"Path": "/music/Artist/New.mp3", "UpdateType": "Created"},
    ]
    assert payloads["emby.test"]["Updates"][1]["Path"] == r"N:\Music\Artist\New.mp3"


def test_failed_server_does_not_consume_the_other_servers_work() -> None:
    fin = "https://jellyfin.test/jellyfin"
    emby = "https://emby.test"
    settings = UserSettings.model_validate(
        {"media_server_jellyfin": server(fin), "media_server_emby": server(emby)}
    )
    credentials = FakeCredentials(
        {
            media_server_credential_reference("jellyfin", fin): "secret-fin",
            media_server_credential_reference("emby", emby): "secret-emby",
        }
    )
    requests = FakeRequests(
        {"/jellyfin/Library/Media/Updated": HttpResponse(503, {}, b"secret diagnostic")}
    )
    result = make_service(settings, credentials, requests).refresh_changes(
        [(r"M:\Music\Artist\Song.mp3", "modified")]
    )
    assert result["jellyfin"]["status"] == "failed"
    assert result["emby"]["status"] == "accepted"
    assert "secret" not in str(result)
    assert len(requests.sent) == 2


def test_a_new_address_cannot_reuse_the_credential_for_the_old_address() -> None:
    old = "https://jellyfin.test/jellyfin"
    new = "https://other.test/jellyfin"
    settings = UserSettings.model_validate({"media_server_jellyfin": server(new)})
    credentials = FakeCredentials(
        {media_server_credential_reference("jellyfin", old): "old-secret"}
    )
    requests = FakeRequests()
    result = make_service(settings, credentials, requests).refresh_changes(
        [(r"M:\Music\Song.mp3", "modified")]
    )
    assert result["jellyfin"]["status"] == "credential_missing"
    assert requests.sent == []


def subsonic(**fields: object) -> HttpResponse:
    return response(
        {
            "subsonic-response": {
                "status": "ok",
                "type": "navidrome",
                "serverVersion": "0.65.0",
                **fields,
            }
        }
    )


def _navidrome_settings(url: str, *, enabled: bool = True) -> UserSettings:
    return UserSettings.model_validate(
        {
            "media_server_navidrome": {
                "enabled": enabled,
                "url": url,
                "username": "scan",
                "mappings": [
                    {"local_root": r"M:\Music", "library_id": 3, "server_folder": "Imports"}
                ],
            }
        }
    )


def test_a_write_never_contacts_navidrome_itself() -> None:
    """Its scan follows the last write (automation/navidrome_operations)."""

    url = "https://navidrome.test"
    requests = FakeRequests()
    credentials = FakeCredentials({media_server_credential_reference("navidrome", url): "unused"})
    service = make_service(_navidrome_settings(url), credentials, requests)
    changes = [(r"M:\Music\Jazz\One.mp3", "modified")]
    assert service.refresh_changes(changes) == {}
    assert credentials.lookups == [] and requests.sent == []
    target = service.preview_changes(changes).targets["Navidrome"]
    assert (target["status"], target["request_count"]) == ("ready", 1)


def test_the_player_key_signs_in_before_the_password_of_an_earlier_release() -> None:
    url = "http://192.168.1.20:4533"
    key = "nds_" + "Synthetic" * 2 + "0001"
    new, old = (
        media_server_credential_reference("navidrome", url),
        navidrome_password_reference(url),
    )
    assert old == new.replace("media-navidrome-api-key-", "media-navidrome-")
    connection = _navidrome_settings(url).media_server_navidrome
    answers = {
        "/rest/getOpenSubsonicExtensions": subsonic(
            openSubsonicExtensions=[
                {"name": "formPost", "versions": [1]},
                {"name": "apiKeyAuthentication", "versions": [1]},
            ],
        ),
        "/rest/tokenInfo": subsonic(tokenInfo={"username": "scan"}),
        "/rest/getUser": subsonic(user={"username": "scan", "adminRole": True}),
        "/rest/getScanStatus": subsonic(scanStatus={"scanning": False}),
    }
    both = FakeCredentials({new: key, old: "synthetic-password"})
    requests = FakeRequests(answers)
    service = make_service(_navidrome_settings(url), both, requests)
    assert service.navidrome_client(connection).check_connection().state == "idle"
    form = parse_qs((requests.sent[-1].body or b"").decode())
    assert form["apiKey"] == [key] and set(form).isdisjoint({"u", "p", "s", "t"})
    assert both.lookups == [new]

    only_password = FakeCredentials({old: "synthetic-password"})
    requests = FakeRequests(answers)
    service = make_service(_navidrome_settings(url), only_password, requests)
    assert service.navidrome_client(connection).check_connection().state == "idle"
    assert "/rest/tokenInfo" not in [urlsplit(item.url).path for item in requests.sent]
    for request in requests.sent:
        assert "synthetic-password" not in request.url + repr(request.body)
    form = parse_qs((requests.sent[-1].body or b"").decode())
    assert form["u"] == ["scan"] and len(form["t"][0]) == 32 and "apiKey" not in form

    with pytest.raises(MediaServerRequestError) as missing:
        make_service(
            _navidrome_settings(url), FakeCredentials({}), FakeRequests()
        ).navidrome_client(connection)
    assert missing.value.reason == "invalid_configuration"


def test_a_trusted_certificate_is_the_only_one_navidrome_may_show() -> None:
    from beatneat.application.media_server_settings import TrustedCertificate

    url = "https://navidrome.home"
    trusted = TrustedCertificate(
        server="navidrome",
        url=url,
        sha256="ab" * 32,
        not_before="2026-01-01T00:00:00+00:00",
        not_after="2027-01-01T00:00:00+00:00",
        other_name=True,
        approved_at="2026-12-13T00:00:00+00:00",
    )
    settings = _navidrome_settings(url).model_copy(
        update={"media_server_trusted_certificates": [trusted]}
    )
    credentials = FakeCredentials({navidrome_password_reference(url): "synthetic-password"})
    client = make_service(settings, credentials, FakeRequests()).navidrome_client(
        settings.media_server_navidrome
    )
    pin = client._requester._pin
    assert pin is not None and (pin._sha256, pin._other_name) == ("ab" * 32, True)


def test_lidarr_warning_requires_exact_component_overlap_with_active_library() -> None:
    url = "https://lidarr.test"
    settings = UserSettings.model_validate({"media_server_lidarr": server(url)})
    credentials = FakeCredentials({media_server_credential_reference("lidarr", url): "fixture"})
    requests = FakeRequests(
        {
            "/api/v1/config/metadataprovider": response({"writeAudioTags": "sync"}),
            "/api/v1/rootfolder": response([{"path": "/music2"}]),
        }
    )
    service = make_service(settings, credentials, requests)
    assert service.check_lidarr([r"M:\Music"])["status"] == "unmapped"
    requests.responses["/api/v1/rootfolder"] = response([{"path": "/music/Artist"}])
    result = service.check_lidarr([r"M:\Music"])
    assert result["status"] == "warning"
    assert result["overlap_count"] == 1
    assert "MusicBrainz" in result["message"]
    assert "/music" not in str(result)
    requests.sent.clear()
    assert service.check_lidarr([r"M:\Backup"])["status"] == "unmapped"
    assert requests.sent == []


def test_large_unicode_paths_are_split_before_the_request_byte_limit() -> None:
    url = "https://jellyfin.test"
    settings = UserSettings.model_validate({"media_server_jellyfin": server(url)})
    credentials = FakeCredentials({media_server_credential_reference("jellyfin", url): "fixture"})
    requests = FakeRequests()
    directory = "\\".join([r"M:\Music", *([chr(0x97F3) * 180] * 9)])
    changes = [(f"{directory}\\Track {index}.mp3", "modified") for index in range(140)]

    result = make_service(settings, credentials, requests).refresh_changes(changes)

    assert result["jellyfin"] == {"status": "accepted", "requested": 140}
    assert len(requests.sent) > 1
    updates = [
        item for request in requests.sent for item in json.loads(request.body or b"{}")["Updates"]
    ]
    assert [item["Path"].rsplit("/", 1)[-1] for item in updates] == [
        f"Track {index}.mp3" for index in range(140)
    ]
