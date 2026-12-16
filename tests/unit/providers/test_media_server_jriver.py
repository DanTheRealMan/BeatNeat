"""JRiver's Media Network client against the fake MCWS server (0.8.63).

The fake (``tests/fake_mcws.py``) is a real HTTP server on 127.0.0.1 with JRiver's documented
quirks and version variants. It fails, and records, any field change sent without the "don't
touch the file" flag, so the last assertion of each change test is that it recorded none.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError
from beatneat.providers.media_server_jriver import (
    DIRTY_FLAG,
    FIRST_FLAG_BUILD,
    QUERY_NAMES,
    SET_INFO,
    VERIFIED_FIELD_WRITE_BUILDS,
    JRiverClient,
    JRiverError,
    JRiverTokenRefused,
    RequestPace,
    _int,
    _xml,
    jriver_probe_request,
    read_jriver_probe,
    support_for,
)

# The fake is a real server on 127.0.0.1; nothing else is ever contacted.
pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]

USER, PASSWORD = "mp3cleaner", "test-password"


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


def _client(fake: FakeMCWS, **requester: object) -> JRiverClient:
    return JRiverClient(
        MediaServerRequester(fake.url, query_names=QUERY_NAMES, **requester),  # type: ignore[arg-type]
        username=USER,
        password=PASSWORD,
    )


def _support(client: JRiverClient):  # type: ignore[no-untyped-def]
    alive = client.alive()
    return support_for(alive.version, alive.version_text)


@pytest.mark.parametrize(
    ("version", "state", "changes"),
    [
        ("33.0.80", "too_old", False),
        ("34.0.10", "too_old", False),
        (".".join(map(str, FIRST_FLAG_BUILD)), "untested", False),
        ("34.0.31", "tested", True),
        ("35.0.40", "untested", False),
        ("36.0.51", "untested", False),
        ("37.0.2", "untested", False),
    ],
)
def test_alive_reads_the_version_and_its_tested_range(
    version: str, state: str, changes: bool
) -> None:
    fake = FakeMCWS(version=version).start()
    try:
        client = _client(fake)
        alive = client.alive()
        assert alive.program == "JRiver Media Center" and alive.platform == "Windows"
        support = support_for(alive.version, alive.version_text)
        assert (support.state, support.field_changes) == (state, changes)
        # "Alive" needs no log-in.
        assert fake.logins == 0
    finally:
        fake.close()


def test_every_field_change_carries_the_dont_touch_flag(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3", rating=4, plays=12)
    client = _client(fake)
    support = _support(client)
    client.set_fields(key, {"Filename": r"M:\Music\A\01 - Song (2).mp3"}, support)
    client.set_fields(
        key, {"Rating": "5", "Number Plays": "13", "Last Played": "1700000000"}, support
    )
    changes = [params for path, params in fake.requests if path == SET_INFO]
    # One field per call: MC 34.0.71 ignores the flag on a CSV list of several fields.
    assert [(params["Field"], params["Value"]) for params in changes] == [
        ("Filename", r"M:\Music\A\01 - Song (2).mp3"),
        ("Rating", "5"),
        ("Number Plays", "13"),
        ("Last Played", "1700000000"),
    ]
    assert all(
        params == {**params, "File": str(key), "FileType": "Key", "Formatted": "0", "Dirty": "0"}
        and set(params) == {"File", "FileType", "Field", "Value", "Formatted", "Dirty"}
        for params in changes
    )
    entry = fake.entries[key]
    assert (entry.filename, entry.rating, entry.plays) == (r"M:\Music\A\01 - Song (2).mp3", 5, 13)
    assert fake.violations == []


@pytest.mark.parametrize(
    "change",
    [
        [("Field", "Rating,Number Plays"), ("Value", "5,13"), ("List", "CSV")],
        [("Field", "Rating,Number Plays"), ("Value", "5,13")],
        [("Field", "Rating"), ("Value", "5"), ("List", "CSV")],
        [("Field", "Rating"), ("Value", "5"), ("Field", "Number Plays"), ("Value", "13")],
        [("Field", "Album"), ("Value", "Other")],
    ],
    ids=["csv_list", "comma_without_list", "list_of_one", "repeated_field", "tag_field"],
)
def test_a_change_of_several_fields_at_once_cannot_be_sent(
    fake: FakeMCWS, change: list[tuple[str, str]]
) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3", rating=4, plays=12)
    client = _client(fake)
    client.login()
    params = [("File", str(key)), ("FileType", "Key"), *change, ("Formatted", "0"), DIRTY_FLAG]
    with pytest.raises(ValueError, match="one field per call"):
        client._authorized(SET_INFO, params, change=True)
    assert [path for path, _params in fake.requests if path == SET_INFO] == []
    assert (fake.entries[key].rating, fake.entries[key].plays) == (4, 12)


def test_a_change_without_the_flag_cannot_be_sent(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    client = _client(fake)
    client.login()
    params = [("File", str(key)), ("FileType", "Key"), ("Field", "Rating"), ("Value", "5")]
    with pytest.raises(ValueError, match="one field per call"):
        client._authorized(SET_INFO, [*params, ("Formatted", "0")], change=True)
    assert [path for path, _params in fake.requests if path == SET_INFO] == []


def test_the_csv_list_parameter_is_not_an_allowed_url_parameter(fake: FakeMCWS) -> None:
    assert "List" not in QUERY_NAMES
    requester = MediaServerRequester(fake.url, query_names=QUERY_NAMES)
    with pytest.raises(MediaServerRequestError, match="unsupported URL parameters"):
        requester.send(
            "GET",
            SET_INFO,
            query=[("File", "1"), ("FileType", "Key"), ("List", "CSV"), ("Dirty", "0")],
        )
    assert fake.requests == []


def test_the_fake_fails_and_records_a_change_without_the_flag(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    requester = MediaServerRequester(fake.url, query_names=QUERY_NAMES)
    token = _client(fake)
    token.login()
    with pytest.raises(MediaServerRequestError):
        requester.send(
            "GET",
            SET_INFO,
            query=[
                ("File", str(key)),
                ("FileType", "Key"),
                ("Field", "Filename"),
                ("Value", r"M:\Music\B\moved.mp3"),
                ("Token", next(iter(fake.tokens))),
            ],
        )
    assert fake.violations[0]["kind"] == "would_move_and_retag"
    assert fake.entries[key].filename == r"M:\Music\A\01 - Song.mp3"


def test_a_build_without_the_flag_gets_no_field_change_at_all() -> None:
    fake = FakeMCWS(version="34.0.10").start()
    try:
        key = fake.add(r"M:\Music\A\01 - Song.mp3")
        client = _client(fake)
        with pytest.raises(JRiverError, match="don't touch the file"):
            client.set_fields(key, {"Filename": r"M:\Music\B\x.mp3"}, _support(client))
        assert not [path for path, _params in fake.requests if path == SET_INFO]
        assert fake.violations == []
    finally:
        fake.close()


def test_an_untested_newer_version_gets_no_field_change() -> None:
    fake = FakeMCWS(version="37.0.2").start()
    try:
        key = fake.add(r"M:\Music\A\01 - Song.mp3")
        client = _client(fake)
        with pytest.raises(JRiverError):
            client.set_fields(key, {"Rating": "3"}, _support(client))
        assert not [path for path, _params in fake.requests if path == SET_INFO]
    finally:
        fake.close()


@pytest.mark.parametrize("field", ["Name", "Artist", "Album", "Genre", "Comment", "Bogus"])
def test_tag_fields_are_never_sent(fake: FakeMCWS, field: str) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    client = _client(fake)
    with pytest.raises(ValueError, match="never sends tag fields"):
        client.set_fields(key, {field: "x"}, _support(client))
    assert not [path for path, _params in fake.requests if path == SET_INFO]


def test_no_changes_answers_as_a_failure_and_counts_as_done(fake: FakeMCWS) -> None:
    # MC 34.0.71: HTTP 500 <Response Status="Failure" Information="No changes."/>.
    key = fake.add(r"M:\Music\A\01 - Song.mp3", rating=4, plays=3)
    client = _client(fake)
    client.set_fields(key, {"Rating": "4", "Number Plays": "5"}, _support(client))
    assert fake.failures == ["No changes."]
    assert (fake.entries[key].rating, fake.entries[key].plays) == (4, 5)
    # Taken as done only once a read-back showed the field holds the value.
    calls = [path.rsplit("/", 1)[-1] for path, _params in fake.requests]
    assert calls[calls.index("SetInfo") + 1] == "GetInfo"


def test_no_changes_is_refused_when_the_read_back_shows_another_value(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3", rating=2)
    fake.no_changes_fields = {"Rating"}
    client = _client(fake)
    with pytest.raises(JRiverError, match="refused the change"):
        client.set_fields(key, {"Rating": "4"}, _support(client))
    assert fake.entries[key].rating == 2 and fake.violations == []


@pytest.mark.parametrize(("field", "value"), [("Rating", ""), ("Last Played", "")])
def test_no_changes_to_an_empty_value_reads_back_as_empty(
    fake: FakeMCWS, field: str, value: str
) -> None:
    # A SetInfo with an empty Value clears a field on MC 34.0.71 (checked 2026-11-29).
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    client = _client(fake)
    client.set_fields(key, {field: value}, _support(client))
    assert fake.failures == ["No changes."]


def test_an_unknown_csv_field_answers_success_so_changes_are_read_back(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3", rating=2)
    fake.fields.pop("Last Played")
    client = _client(fake)
    client.set_fields(key, {"Rating": "3", "Last Played": "1700000000"}, _support(client))
    entry = client.entry(key)
    assert entry is not None and entry.rating == 3


def test_a_refused_change_comes_as_xml_with_http_500(fake: FakeMCWS) -> None:
    client = _client(fake)
    with pytest.raises(JRiverError, match="refused the change"):
        client.set_fields(999, {"Rating": "3"}, _support(client))


def test_the_token_stays_in_memory_and_an_expired_one_logs_in_again(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    client = _client(fake)
    assert client.entry(key) is not None
    assert fake.logins == 1
    fake.expire_tokens()
    assert client.entry(key) is not None
    assert fake.logins == 2
    # The password went over the wire only at the two log-ins.
    assert sum(1 for path, _p in fake.requests if path.endswith("/Authenticate")) == 2


def test_jriver_gives_one_token_per_computer_and_an_anonymous_log_in_downgrades_it(
    fake: FakeMCWS,
) -> None:
    # MC 34.0.71 (2026-11-29): two write log-ins from one computer got the same token, a log-in
    # with no credentials answered that token too, and the write session's next change got 401.
    fake.everyone_can_read = True
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    first, second = _client(fake), _client(fake)
    first.login()
    second.login()
    assert first._session()[0] == second._session()[0]
    assert _client(fake).everyone_can_read() is True  # another session's probe
    with pytest.raises(JRiverTokenRefused):
        first.set_fields(key, {"Rating": "3"}, _support(first))
    assert fake.entries[key].rating == 0
    # It logged in again, which made the token a write user's again: the change goes now.
    first.set_fields(key, {"Rating": "3"}, _support(first))
    assert fake.entries[key].rating == 3 and fake.violations == []


def test_the_everyone_probe_leaves_its_own_write_session_writable(fake: FakeMCWS) -> None:
    fake.everyone_can_read = True
    key = fake.add(r"M:\Music\A\01 - Song.mp3")
    client = _client(fake)
    client.login()
    assert client.everyone_can_read() is True
    # The probe turned the computer's token anonymous; the client logged in again after it.
    client.set_fields(key, {"Rating": "3"}, _support(client))
    assert fake.entries[key].rating == 3
    assert fake.authentications == ["user", "anonymous", "user"]


def test_a_refused_password_is_said_plainly() -> None:
    fake = FakeMCWS(users={USER: "another"}).start()
    try:
        with pytest.raises(JRiverError, match="refused the Media Network user") as error:
            _client(fake).login()
        assert error.value.status == 401
        assert "another" not in str(error.value)
    finally:
        fake.close()


def test_the_everyone_access_is_detected_by_a_login_without_credentials() -> None:
    open_fake = FakeMCWS(everyone_can_read=True).start()
    closed_fake = FakeMCWS().start()
    try:
        assert _client(open_fake).everyone_can_read() is True
        assert _client(closed_fake).everyone_can_read() is False
    finally:
        open_fake.close()
        closed_fake.close()


def test_a_known_version_without_verified_file_safety_stays_read_only() -> None:
    assert not support_for((34, 0, 70), "34.0.70").field_changes
    assert not support_for((34, 0, 72), "34.0.72").field_changes


def test_the_build_checked_on_a_real_install_is_the_shipped_verified_build() -> None:
    # The module's fixture swaps in the fake server's build; this is the list imported as shipped.
    # MC 34.0.71 passed with one field per call (it ignores Dirty=0 on a CSV list).
    assert sorted(VERIFIED_FIELD_WRITE_BUILDS) == [(34, 0, 71)]


def test_builds_before_the_flag_are_too_old() -> None:
    assert support_for((34, 0, 14), "34.0.14").state == "too_old"
    assert support_for((34, 0, 15), "34.0.15").state == "untested"


def test_a_read_only_connection_can_check_but_cannot_write(
    fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.everyone_can_read = True
    anonymous = fake._authenticate
    monkeypatch.setattr(fake, "_authenticate", lambda _authorization: anonymous(None))
    client = _client(fake)
    assert client.fields()
    assert client.read_only is True
    with pytest.raises(JRiverError, match="read-only"):
        # 0.8.64 (bus 0120): one file, never a folder.
        client.import_file(r"M:\Music\01.mp3")
    assert not [path for path, _ in fake.requests if path.endswith("/Import")]


def test_integral_response_values_keep_exact_precision_and_reject_malformed_numbers() -> None:
    assert _int("9007199254740993") == 9007199254740993
    assert _int("3.5") is None
    assert _int("Infinity") is None


def test_flat_response_policy_applies_even_to_utf16() -> None:
    assert _xml('<Response Status="OK"/>'.encode("utf-16")).tag == "Response"
    with pytest.raises(JRiverError, match="invalid answer"):
        _xml('<!DOCTYPE Response><Response Status="OK"/>'.encode("utf-16"))


def test_a_read_only_user_is_refused(fake: FakeMCWS) -> None:
    fake.users.clear()
    fake.everyone_can_read = True
    client = JRiverClient(
        MediaServerRequester(fake.url, query_names=QUERY_NAMES), username="x", password="y"
    )
    with pytest.raises(JRiverError):
        client.login()


def test_folder_reads_keep_only_the_folders_direct_files(fake: FakeMCWS) -> None:
    fake.add(r"M:\Music\Artist\Album [Live]\01 - Song.mp3")
    fake.add(r"M:\Music\Artist\Album [Live]\02 - Other.mp3")
    fake.add(r"M:\Music\Artist\Album [Live]\CD2\01 - Deep.mp3")
    fake.add(r"M:\Music\Artist\Album\01 - Song.mp3")
    client = _client(fake)
    names = sorted(
        entry.filename for entry in client.folder_entries(r"m:\music\artist\album [live]", "\\")
    )
    assert names == [
        r"M:\Music\Artist\Album [Live]\01 - Song.mp3",
        r"M:\Music\Artist\Album [Live]\02 - Other.mp3",
    ]
    assert client.entry_by_path(r"M:\Music\Artist\Album\01 - SONG.mp3", "\\") is not None
    assert client.entry_by_path(r"M:\Music\Artist\Album\03.mp3", "\\") is None


def test_mpl_answers_are_read_when_json_is_not_spoken(fake: FakeMCWS) -> None:
    fake.json_search = False
    fake.add(r"M:\Music\A\01 & 02 <Song>.mp3", rating=3, plays=2)
    found = _client(fake).folder_entries(r"M:\Music\A", "\\")
    assert [(entry.filename, entry.rating, entry.plays) for entry in found] == [
        (r"M:\Music\A\01 & 02 <Song>.mp3", 3, 2)
    ]


def test_the_field_list_reports_which_fields_are_saved_in_tags(fake: FakeMCWS) -> None:
    fields = {field.name: field.saved_in_tags for field in _client(fake).fields()}
    assert fields["Genre"] is True and fields["Number Plays"] is False


def test_an_answer_past_the_limit_is_named_too_large(fake: FakeMCWS) -> None:
    fake.add_many(rf"M:\Music\Big\{index:06d} - {'x' * 120}.mp3" for index in range(8_000))
    with pytest.raises(MediaServerRequestError) as error:
        _client(fake).folder_entries(r"M:\Music\Big", "\\")
    assert error.value.reason == "too_large"


def test_a_closed_program_is_unreachable(fake: FakeMCWS) -> None:
    client = _client(fake)
    fake.close()
    with pytest.raises(MediaServerRequestError) as error:
        client.alive()
    assert error.value.reason == "unreachable"


def test_a_slow_answer_ends_within_the_time_limit(fake: FakeMCWS) -> None:
    fake.delay_seconds = 1.5
    requester = MediaServerRequester(fake.url, query_names=QUERY_NAMES)
    with pytest.raises(MediaServerRequestError):
        requester.send("GET", "/MCWS/v1/Alive", timeout=0.5, deadline=0.8)


def test_only_mcws_calls_and_allowed_parameters_are_sent(fake: FakeMCWS) -> None:
    client = _client(fake)
    with pytest.raises(ValueError, match="not one BeatNeat sends"):
        client._send("/MCWS/v1/Library/Delete")
    requester = MediaServerRequester(fake.url, query_names=QUERY_NAMES)
    with pytest.raises(MediaServerRequestError, match="unsupported URL parameters"):
        requester.send("GET", "/MCWS/v1/Alive", query=[("DeleteMode", "1")])
    # The servers before JRiver keep their single f=json parameter.
    default = MediaServerRequester(fake.url)
    with pytest.raises(MediaServerRequestError):
        default.send("GET", "/MCWS/v1/Alive", query=[("Token", "x")])


def test_requests_are_paced() -> None:
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    pace = RequestPace(20, clock=lambda: now[0], sleep=sleep)
    for _ in range(5):
        pace.wait()
    assert slept == pytest.approx([0.05, 0.05, 0.05, 0.05])
    with pytest.raises(ValueError):
        RequestPace(0)


def test_the_stored_key_probe_logs_in_and_keeps_no_token(fake: FakeMCWS) -> None:
    request = jriver_probe_request(fake.url, USER, PASSWORD, is_cancelled=lambda: False)
    assert request.url.endswith("/MCWS/v1/Authenticate")
    assert request.headers["Authorization"].startswith("Basic ")
    ok = HttpResponse(200, {}, b'<Response Status="OK"><Item Name="Token">abc</Item></Response>')
    assert read_jriver_probe(ok) == "ok"
    assert read_jriver_probe(HttpResponse(401, {}, b"")) == "rejected"
    read_only = HttpResponse(
        200,
        {},
        b'<Response Status="OK"><Item Name="Token">a</Item><Item Name="ReadOnly">1</Item>'
        b"</Response>",
    )
    assert read_jriver_probe(read_only) == "forbidden"
    assert read_jriver_probe(HttpResponse(200, {}, b"<!DOCTYPE x><x/>")) == "unexpected_response"
    with pytest.raises(ValueError):
        jriver_probe_request(fake.url, "", PASSWORD, is_cancelled=lambda: False)


def test_answers_with_a_dtd_are_refused(fake: FakeMCWS) -> None:
    class Hostile:
        def send(self, *_args: object, **_kwargs: object) -> HttpResponse:
            return HttpResponse(200, {}, b'<!DOCTYPE r [<!ENTITY e "x">]><Response Status="OK"/>')

    client = JRiverClient(Hostile(), username=USER, password=PASSWORD)  # type: ignore[arg-type]
    with pytest.raises(JRiverError, match="invalid answer"):
        client.alive()
