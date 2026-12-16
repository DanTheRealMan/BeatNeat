"""Plugins that propose, phase 2: the JSON frames of the plugin world, read strictly."""

from __future__ import annotations

import json

import pytest

from beatneat.application.plugin_frames import (
    MAX_BATCH_PROPOSALS,
    MAX_FETCH_FRAME_BYTES,
    MAX_FRAME_BYTES,
    FetchRequest,
    PluginProtocolError,
    StoreSetRequest,
    encode,
    host_request,
    ok,
    ready,
    refused,
    results,
)


def test_host_frames_are_compact_with_their_type_first() -> None:
    text = encode({"tracks": [], "type": "run_batch"})
    assert text == '{"type":"run_batch","tracks":[]}'
    # A hand-written component tells the host's frames apart by the byte after "type":"
    assert text[9] == "r" and encode({"type": "initialize"})[9] == "i"
    with pytest.raises(PluginProtocolError):
        encode({"value": 1})
    with pytest.raises(ValueError):
        encode({"type": "x", "value": float("nan")})
    with pytest.raises(PluginProtocolError, match="larger"):
        encode({"type": "x", "pad": "a" * MAX_FRAME_BYTES})
    big = encode(
        {"type": "fetched", "body": "a" * (2 * MAX_FRAME_BYTES)}, limit=MAX_FETCH_FRAME_BYTES
    )
    assert len(big) > MAX_FRAME_BYTES
    assert json.loads(refused("No.")) == {"type": "refused", "reason": "No."}


def test_the_plugins_answers_are_read_strictly() -> None:
    assert ready('{"type":"ready","api":"1.0"}').api == "1.0"
    assert ready('{"type":"ready","api":"1.4"}').api == "1.4"
    with pytest.raises(PluginProtocolError, match="another major version"):
        ready('{"type":"ready","api":"2.0"}')
    with pytest.raises(PluginProtocolError, match="entries this version does not read"):
        ready('{"type":"ready","api":"1.0","debug":true}')
    parsed = results('{"type":"results","proposals":[{"track":"t1"}]}')
    assert parsed.proposals == [{"track": "t1"}] and parsed.findings == []
    with pytest.raises(PluginProtocolError, match="more items"):
        results(json.dumps({"type": "results", "proposals": [{}] * (MAX_BATCH_PROPOSALS + 1)}))
    with pytest.raises(PluginProtocolError, match="shape"):
        results('{"type":"results","proposals":"all"}')
    assert ok('{"type":"ok"}').type == "ok"
    with pytest.raises(PluginProtocolError, match="shape"):
        ok('{"type":"results"}')


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (b'{"type":"ok"}', "is text"),
        ("not json", "not valid JSON"),
        ('{"type":"ok","n":Infinity}', "not valid JSON"),
        ("[" * 100_000 + "]" * 100_000, "not valid JSON"),
        ('{"type":"ok","pad":"' + "é" * (MAX_FRAME_BYTES // 2) + '"}', "larger than 1 MiB"),
    ],
    ids=["bytes", "not-json", "infinity", "deep-nesting", "over-1-mib"],
)
def test_broken_frames_are_refused_in_plain_words(text: object, message: str) -> None:
    with pytest.raises(PluginProtocolError, match=message) as refusal:
        ok(text)
    assert "éé" not in str(refusal.value)


def test_the_plugins_requests_are_one_of_five() -> None:
    fetch = host_request('{"type":"fetch","url":"https://catalogue.example.test/x"}')
    assert isinstance(fetch, FetchRequest)
    stored = host_request('{"type":"store_set","key":"cache:v1.a-b_c","value":[1,{"a":null}]}')
    assert isinstance(stored, StoreSetRequest) and stored.value == [1, {"a": None}]
    for frame in (
        '{"type":"fetch","url":"x"}',
        '{"type":"store_get","key":"has space"}',
        '{"type":"store_get","key":"' + "k" * 129 + '"}',
        '{"type":"log","level":"shout","message":"hi"}',
        '{"type":"progress","done":"1","total":2}',
        '{"type":"spawn","command":"sh"}',
    ):
        with pytest.raises(PluginProtocolError):
            host_request(frame)
