"""Navidrome's scoped scan requests through an in-memory fake."""

import hashlib
import json
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from types import SimpleNamespace
from typing import Literal

import pytest

from beatneat import APP_NAME
from beatneat.providers import media_server_navidrome
from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_navidrome import (
    NavidromeClient,
    NavidromeScanResult,
    NavidromeScanTarget,
)

DISCOVER = "/rest/getOpenSubsonicExtensions"
STATUS = "/rest/getScanStatus"
START = "/rest/startScan"
TOKEN_INFO = "/rest/tokenInfo"
USER = "/rest/getUser"
_FIXTURE_KEY = "nds_" + "Synthetic" * 2 + "0001"
_USERNAME = "library-admin"
_ACCOUNT_PATHS = [DISCOVER, TOKEN_INFO, USER]


def _envelope(
    *,
    server_type: str = "navidrome",
    version: str = "0.65.0",
    status: str = "ok",
    **body: object,
) -> dict[str, object]:
    return {
        "subsonic-response": {
            "status": status,
            "type": server_type,
            "serverVersion": version,
            **body,
        }
    }


def _extensions(**metadata: str) -> dict[str, object]:
    return _envelope(
        openSubsonicExtensions=[
            {"name": "formPost", "versions": [1]},
            {"name": "apiKeyAuthentication", "versions": [1]},
        ],
        **metadata,
    )


class FakeRequester:
    def __init__(self, *replies: object, base_url: str = "https://navidrome.test") -> None:
        self.base_url = base_url
        self.replies = deque(replies)
        self.bounds: list[tuple[float, float]] = []
        self.requests: list[
            tuple[
                str,
                str,
                Mapping[str, str] | None,
                Mapping[str, str] | None,
                object,
                Sequence[tuple[str, str]] | None,
            ]
        ] = []

    def send(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        query: Mapping[str, str] | None = None,
        document: object = None,
        form: Sequence[tuple[str, str]] | None = None,
        timeout: float = 5.0,
        deadline: float = 12.0,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> HttpResponse:
        self.requests.append((method, path, headers, query, document, form))
        self.bounds.append((timeout, deadline))
        reply = self.replies.popleft()
        if isinstance(reply, MediaServerRequestError):
            raise reply
        body = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        return HttpResponse(200, {}, body)


def _token(username: str = _USERNAME) -> dict[str, object]:
    return _envelope(tokenInfo={"username": username})


def _user(*, admin: bool = True) -> dict[str, object]:
    return _envelope(user={"username": _USERNAME, "adminRole": admin})


def _authorized(*replies: object) -> FakeRequester:
    return FakeRequester(_extensions(), _token(), _user(), *replies)


def _client(requester: FakeRequester) -> NavidromeClient:
    return NavidromeClient(requester, username=_USERNAME, api_key=_FIXTURE_KEY)


def _idle(nanos: int = 1) -> dict[str, object]:
    return _envelope(
        scanStatus={
            "scanning": False,
            "scanType": "quick",
            "lastScan": f"2026-12-10T03:04:05.{nanos:09d}Z",
        }
    )


def test_whole_scan_omits_every_target_and_its_reply_does_not_authorize_another_start():
    requester = _authorized(_idle(), _idle(2), _idle(3))
    client = _client(requester)
    with pytest.raises(ValueError, match="status"):
        client.request_scan()
    assert not requester.requests
    initial = client.read_status()
    assert initial.last_scan == "2026-12-10T03:04:05.000000001Z"
    assert client.request_scan() is None
    with pytest.raises(ValueError, match="status"):
        client.request_scan()
    assert client.read_status().last_scan == "2026-12-10T03:04:05.000000003Z"
    assert [request[1] for request in requester.requests] == [
        *_ACCOUNT_PATHS,
        STATUS,
        START,
        STATUS,
    ]
    form = requester.requests[-2][-1]
    assert form and ("fullScan", "false") in form and "target" not in dict(form)


def test_selective_requests_are_full_scans_only_after_an_idle_status():
    requester = _authorized(_envelope(scanStatus={"scanning": True}), _idle(), _idle())
    client = _client(requester)
    target = NavidromeScanTarget(2, "Artist/Album")
    assert client.read_status().state == "running"
    with pytest.raises(ValueError, match="status"):
        client.request_scan(restored=(target,))
    assert client.read_status().state == "idle"
    client.request_scan(restored=(target, target))
    form = requester.requests[-1][-1]
    assert form and ("fullScan", "true") in form
    assert [item for key, item in form if key == "target"] == ["2:Artist/Album"]
    assert [request[1] for request in requester.requests] == [
        *_ACCOUNT_PATHS,
        STATUS,
        STATUS,
        START,
    ]


def test_success_http_status_with_xml_is_a_refusal_without_remote_text():
    requester = _authorized(
        _idle(), b'<?xml version="1.0"?><response status="failed">private</response>'
    )
    client = _client(requester)
    client.read_status()
    with pytest.raises(MediaServerRequestError, match="refused") as error:
        client.request_scan()
    assert "private" not in str(error.value)
    assert error.value.reason == "failed"


def test_an_idle_status_is_consumed_even_if_the_start_reply_was_lost():
    requester = _authorized(_idle(), MediaServerRequestError("Private", reason="slow"))
    client = _client(requester)
    client.read_status()
    with pytest.raises(MediaServerRequestError):
        client.request_scan()
    with pytest.raises(ValueError, match="status"):
        client.request_scan()
    assert requester.requests[-1][1] == START


def test_scan_uses_exact_repeatable_targets_and_player_key_in_post_form() -> None:
    requester = FakeRequester(
        _extensions(version="0.65.0 (dcafe12)"),
        _token(),
        _user(),
        _envelope(scanStatus={"scanning": False}),
        _envelope(scanStatus={"scanning": True, "count": 7}),
    )
    rock = NavidromeScanTarget(4, "Rock & Roll/Live #1")
    classical = NavidromeScanTarget(9, "Classical/Éditions")
    client = _client(requester)
    client.read_status()
    client.request_scan(restored=[rock, classical, rock])

    assert requester.requests[0] == ("GET", DISCOVER, None, {"f": "json"}, None, None)
    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS, START]
    for method, path, headers, query, document, form in requester.requests[1:]:
        assert method == "POST"
        assert _FIXTURE_KEY not in repr((path, query, headers, document))
        assert form is not None
        auth = dict(form)
        assert (auth["v"], auth["c"], auth["f"], auth["apiKey"]) == (
            "1.16.1",
            APP_NAME,
            "json",
            _FIXTURE_KEY,
        )
        assert set(auth).isdisjoint({"u", "p", "s", "t"})
        if path != START:
            assert "target" not in auth
        else:
            assert [value for key, value in form if key == "target"] == [
                "4:Rock & Roll/Live #1",
                "9:Classical/Éditions",
            ]


@pytest.mark.parametrize(
    ("scan_status", "state"),
    [
        ({"scanning": True, "error": "Earlier failure"}, "running"),
        ({"scanning": False}, "idle"),
        ({"scanning": False, "error": "Fake sensitive diagnostic"}, "failed"),
    ],
)
def test_read_reports_observed_scanner_state_without_raw_error(
    scan_status: dict[str, object], state: Literal["running", "idle", "failed"]
) -> None:
    requester = _authorized(_envelope(scanStatus=scan_status))

    assert _client(requester).check_connection() == NavidromeScanResult(state, requested=False)
    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS]


@pytest.mark.parametrize(
    "reply",
    [
        _extensions(version="0.64.2"),
        _extensions(version="0.65.0-rc.1"),
        _extensions(version="development"),
        _extensions(server_type="other-server"),
        _envelope(openSubsonicExtensions=[]),
        _envelope(openSubsonicExtensions=[{"name": "formPost", "versions": [1]}]),
        _envelope(openSubsonicExtensions=[{"name": "apiKeyAuthentication", "versions": [1]}]),
        _envelope(
            openSubsonicExtensions=[
                {"name": "formPost", "versions": [True]},
                {"name": "apiKeyAuthentication", "versions": [1]},
            ]
        ),
    ],
)
def test_unproven_scope_or_form_support_refuses_before_sending_auth(reply: object) -> None:
    requester = FakeRequester(reply)

    with pytest.raises(RuntimeError, match="Navidrome"):
        _client(requester).read_status()

    assert requester.requests == [("GET", DISCOVER, None, {"f": "json"}, None, None)]


@pytest.mark.parametrize(
    "reply",
    [
        b"bad JSON containing a fake secret",
        _envelope(status="failed", error={"code": 40, "message": "Fake password in response"}),
        _envelope(scanStatus={"scanning": 1}),
        _envelope(scanStatus={"scanning": False, "error": ["Fake invalid error"]}),
    ],
)
def test_bad_status_fails_closed_without_echoing_response(reply: object) -> None:
    requester = _authorized(reply)

    with pytest.raises(RuntimeError, match="Navidrome") as caught:
        _client(requester).read_status()

    assert "fake" not in str(caught.value).casefold()
    assert caught.value.__suppress_context__ or caught.value.__context__ is None
    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS]


@pytest.mark.parametrize(
    ("library_id", "folder"),
    [
        (0, "Album"),
        (True, "Album"),
        (1, "/Album"),
        (1, "Artist/../Album"),
        (1, "."),
        (1, "Artist//Album"),
        (1, "M:Album"),
        (1, r"Artist\Album"),
        (1, "Album\nOther"),
        (1, "Album "),
    ],
)
def test_invalid_target_cannot_expand_scope(library_id: int, folder: str) -> None:
    with pytest.raises(ValueError, match="Navidrome"):
        NavidromeScanTarget(library_id, folder)


def test_scope_is_rechecked_on_authenticated_status_before_start() -> None:
    requester = _authorized(_envelope(version="0.64.2", scanStatus={"scanning": False}))

    with pytest.raises(MediaServerRequestError, match=r"0\.65\.0 or newer"):
        _client(requester).read_status()

    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS]


def test_rejected_start_reports_only_sanitized_permissions_error_and_does_not_retry() -> None:
    requester = _authorized(
        _envelope(scanStatus={"scanning": False}),
        _envelope(status="failed", error={"code": 50, "message": "Fake sensitive diagnostic"}),
    )

    client = _client(requester)
    client.read_status()
    with pytest.raises(MediaServerRequestError, match="administrator") as caught:
        client.request_scan()

    assert "Fake sensitive diagnostic" not in str(caught.value)
    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS, START]


def test_check_connection_reads_account_and_scan_status_without_starting_a_scan() -> None:
    requester = _authorized(
        _envelope(
            scanStatus={
                "scanning": True,
                "scanType": "quick-selective",
                "lastScan": "2026-12-12T15:04:05.123456789Z",
            }
        )
    )
    assert _client(requester).check_connection() == NavidromeScanResult(
        "running",
        requested=False,
        scan_type="quick-selective",
        last_scan="2026-12-12T15:04:05.123456789Z",
    )
    assert [request[1] for request in requester.requests] == [*_ACCOUNT_PATHS, STATUS]
    user_form = requester.requests[2][-1]
    assert user_form is not None
    assert ("username", _USERNAME) in user_form


@pytest.mark.parametrize(
    ("replies", "reason", "paths"),
    [
        ([_token("different-user")], "wrong_user", [DISCOVER, TOKEN_INFO]),
        ([_envelope(tokenInfo={})], "malformed", [DISCOVER, TOKEN_INFO]),
        ([_token(), _user(admin=False)], "forbidden", _ACCOUNT_PATHS),
        (
            [_envelope(status="failed", error={"code": 44, "message": _FIXTURE_KEY})],
            "rejected",
            [DISCOVER, TOKEN_INFO],
        ),
        (
            [_token(), _envelope(user={"username": _USERNAME, "adminRole": "true"})],
            "malformed",
            _ACCOUNT_PATHS,
        ),
    ],
)
def test_wrong_account_or_invalid_admin_proof_prevents_scan(
    replies: list[dict[str, object]], reason: str, paths: list[str]
) -> None:
    requester = FakeRequester(_extensions(), *replies)
    with pytest.raises(MediaServerRequestError) as caught:
        _client(requester).read_status()
    assert caught.value.reason == reason
    assert _FIXTURE_KEY not in str(caught.value)
    assert [request[1] for request in requester.requests] == paths


@pytest.mark.parametrize("key", ["synthetic-password", _FIXTURE_KEY + "\n"])
def test_password_like_input_is_never_sent_as_a_player_key(key: str) -> None:
    requester = FakeRequester()
    with pytest.raises(MediaServerRequestError) as caught:
        NavidromeClient(requester, username=_USERNAME, api_key=key)
    assert caught.value.reason == "invalid_configuration"
    assert key not in str(caught.value)
    assert requester.requests == []


def test_a_password_of_an_earlier_release_goes_on_signing_in() -> None:
    """0.59 to 0.64 have no player keys, and 0.8.65 worked with them."""

    requester = FakeRequester(
        _envelope(version="0.59.0", openSubsonicExtensions=[{"name": "formPost", "versions": [1]}]),
        _envelope(version="0.59.0", user={"username": _USERNAME, "adminRole": True}),
        _envelope(version="0.59.0", scanStatus={"scanning": False}),
        _envelope(version="0.59.0", scanStatus={"scanning": True}),
        base_url="http://192.168.1.20:4533",
    )
    client = NavidromeClient(requester, username=_USERNAME, password="Beyoncé 1")
    assert client.check_connection().state == "idle"
    client.request_scan()
    assert [request[1] for request in requester.requests] == [DISCOVER, USER, STATUS, START]
    salts = set()
    for request in requester.requests[1:]:
        form = dict(request[-1] or ())
        proof = hashlib.md5(("Beyoncé 1" + form["s"]).encode(), usedforsecurity=False)
        assert (form["u"], form["t"]) == (_USERNAME, proof.hexdigest())
        assert "apiKey" not in form and "p" not in form
        assert "Beyonc" not in repr(request)
        salts.add(form["s"])
    assert len(salts) == 3


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [(200, "redirected", "redirected"), (429, "", "rate_limited"), (None, "tls", "tls")],
)
def test_connection_error_uses_fixed_message_without_hostile_details(
    status: int | None, reason: str, expected: str
) -> None:
    requester = FakeRequester(
        _extensions(), MediaServerRequestError(_FIXTURE_KEY, status=status, reason=reason)
    )
    with pytest.raises(MediaServerRequestError) as caught:
        _client(requester).check_connection()
    assert caught.value.reason == expected
    assert _FIXTURE_KEY not in str(caught.value)
    assert caught.value.__suppress_context__
    assert [request[1] for request in requester.requests] == [DISCOVER, TOKEN_INFO]


def test_connection_has_one_deadline_and_checks_it_before_authorizing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    times = iter((10.0, 10.0, 11.0, 12.0))
    monkeypatch.setattr(
        media_server_navidrome, "time", SimpleNamespace(monotonic=lambda: next(times))
    )
    requester = FakeRequester(_extensions(), _token())
    with pytest.raises(MediaServerRequestError) as caught:
        _client(requester).check_connection(deadline=12.0)
    assert caught.value.reason == "slow"
    assert requester.bounds == [(2.0, 2.0)]
    assert [request[1] for request in requester.requests] == [DISCOVER]


def test_cancelled_before_any_request() -> None:
    requester = FakeRequester()
    with pytest.raises(MediaServerRequestError) as caught:
        _client(requester).check_connection(is_cancelled=lambda: True)
    assert caught.value.reason == "cancelled"
    assert requester.requests == []


def test_scan_type_cannot_echo_credentials() -> None:
    requester = _authorized(_envelope(scanStatus={"scanning": False, "scanType": _FIXTURE_KEY}))
    result = _client(requester).check_connection()
    assert result.scan_type is None
    assert _FIXTURE_KEY not in repr(result)
