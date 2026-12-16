"""Library Catalogue Source: synthetic catalogue records on a fake ``.test`` host.

No test reaches the real catalogue: the fake host below answers each fetch as the app's broker
would (a page, a failure, a refusal). The plugin is told its granted host in ``initialize``, so
here it asks ``catalogue.example.test``. Every case where the catalogue cannot be asked or read
gives no evidence at all, never a conflict. The repository's integration test runs the same
cases through the app's broker (a 429, an oversized answer, a redirect to an undeclared host).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from library_catalogue_source import CONTRIBUTION, PLUGIN  # noqa: E402
from library_catalogue_source.catalogue import (  # noqa: E402
    CatalogueAnswerError,
    matching,
    query_url,
    records,
    same_name,
)

HOST = "catalogue.example.test"
MARC = "http://www.loc.gov/MARC21/slim"


def marc_record(
    identifier: str,
    title: str,
    creator: str,
    *,
    year: str | None = "2031",
    label: str | None = "Invented Label",
    tracks: int | None = 3,
    extent: str | None = None,
) -> str:
    """One synthetic MARC 21 record of a recording."""

    fields = [
        f'<controlfield tag="001">{identifier}</controlfield>',
        f'<datafield tag="100" ind1="1" ind2=" "><subfield code="a">{creator}</subfield>'
        "</datafield>",
        f'<datafield tag="245" ind1="1" ind2="0"><subfield code="a">{title} /</subfield>'
        "</datafield>",
    ]
    if year or label:
        sub = ""
        if label:
            sub += f'<subfield code="b">{label},</subfield>'
        if year:
            sub += f'<subfield code="c">[{year}]</subfield>'
        fields.append(f'<datafield tag="264" ind1=" " ind2="1">{sub}</datafield>')
    if tracks:
        titles = "".join(
            f'<subfield code="t">Invented Track {number}</subfield>'
            for number in range(1, tracks + 1)
        )
        fields.append(f'<datafield tag="505" ind1="0" ind2="0">{titles}</datafield>')
    if extent:
        fields.append(
            f'<datafield tag="300" ind1=" " ind2=" "><subfield code="a">{extent}</subfield>'
            "</datafield>"
        )
    body = "".join(fields)
    return f'<record><recordData><record xmlns="{MARC}">{body}</record></recordData></record>'


def sru_answer(*items: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        f"<numberOfRecords>{len(items)}</numberOfRecords><records>{''.join(items)}</records>"
        "</searchRetrieveResponse>"
    )


ONE = sru_answer(marc_record("1001", "Harbour Lights", "Vale, Oda"))


class FakeCatalogue:
    """The app's side of ``host(frame)``: a broker answering fetches with ``answer``, and a
    store."""

    def __init__(self, answer: Callable[[str], dict[str, Any]]) -> None:
        self.answer = answer
        self.fetched: list[str] = []
        self.store: dict[str, Any] = {}
        self.logs: list[str] = []

    def __call__(self, frame: str) -> str:
        request = json.loads(frame)
        kind = request["type"]
        if kind == "fetch":
            self.fetched.append(request["url"])
            return json.dumps(self.answer(request["url"]))
        if kind == "store_get":
            return json.dumps({"type": "value", "value": self.store.get(request["key"])})
        if kind == "store_set":
            if request["value"] is None:
                self.store.pop(request["key"], None)
            else:
                self.store[request["key"]] = request["value"]
            return '{"type":"ok"}'
        if kind == "log":
            self.logs.append(request["message"])
        return '{"type":"ok"}'


def page(
    body: str, status: int = 200, content_type: str = "application/xml"
) -> Callable[[str], dict[str, Any]]:
    return lambda url: {
        "type": "fetched",
        "status": status,
        "content_type": content_type,
        "body": body,
    }


def refused(reason: str) -> Callable[[str], dict[str, Any]]:
    return lambda url: {"type": "refused", "reason": reason}


def failed(url: str) -> dict[str, Any]:
    return {"type": "failed", "reason": "The request failed."}


def track(ref: str = "t1", **values: Any) -> dict[str, Any]:
    return {
        "ref": ref,
        "title": f"Invented Track {ref[1:]}",
        "artist": "Oda Vale",
        "album_artist": "Oda Vale",
        "album": "Harbour Lights",
        "date": None,
        "publisher": None,
        "track_total": 3,
        **values,
    }


def run(
    host: FakeCatalogue,
    tracks: list[dict[str, Any]],
    *,
    granted: list[str] | None = None,
    run_id: str = "run-1",
    album: dict[str, Any] | None = None,
    **options: Any,
) -> dict[str, Any]:
    PLUGIN.bind(host)
    grants = {"network": [HOST] if granted is None else granted}
    PLUGIN.handle(json.dumps({"type": "initialize", "api": "1.0", "grants": grants}))
    frame = {
        "type": "run_batch",
        "contribution": CONTRIBUTION,
        "run": run_id,
        "batch": {"index": 1, "count": 1},
        "album": album or {"tracks": len(tracks), "part": 1, "parts": 1},
        "tracks": tracks,
        "options": options,
    }
    return dict(json.loads(PLUGIN.handle(json.dumps(frame))))


ALBUM = [track("t1"), track("t2"), track("t3")]


def test_one_matching_record_proposes_the_date_for_tracks_without_one() -> None:
    host = FakeCatalogue(page(ONE))
    results = run(host, ALBUM)
    assert [item["fields"] for item in results["proposals"]] == [{"date": "2031"}] * 3
    proposal = results["proposals"][0]
    assert "exactly one record" in proposal["reason"]
    assert proposal["evidence"][0]["url"].startswith(f"https://{HOST}/sru/dnb?")
    albums = [item for item in results["evidence"] if item["field"] == "album"]
    assert len(albums) == 3 and all(item["supports"] for item in albums)
    # One request for the whole album, on the granted host only.
    [url] = host.fetched
    assert urlsplit(url).hostname == HOST
    query = parse_qs(urlsplit(url).query)["query"][0]
    assert query == 'tit="Harbour Lights" and per="Oda Vale"'


@pytest.mark.parametrize(
    ("date", "supports"),
    [("2031", True), ("2031-05-01", True), ("2029", False)],
)
def test_a_track_with_a_date_gets_evidence_and_no_proposal(date: str, supports: bool) -> None:
    host = FakeCatalogue(page(ONE))
    results = run(host, [track("t1", date=date), track("t2", date=date), track("t3", date=date)])
    assert results["proposals"] == []
    dates = [item for item in results["evidence"] if item["field"] == "date"]
    assert len(dates) == 3 and all(item["supports"] is supports for item in dates)
    assert all(item["weight"] == (0.6 if supports else 0.4) for item in dates)


@pytest.mark.parametrize(("label", "supports"), [("Invented Label", True), ("Other", False)])
def test_the_label_is_evidence_too(label: str, supports: bool) -> None:
    results = run(FakeCatalogue(page(ONE)), [track(f"t{n}", publisher=label) for n in (1, 2, 3)])
    labels = [item for item in results["evidence"] if item["field"] == "publisher"]
    assert [item["supports"] for item in labels] == [supports] * 3


NOTHING = [
    ("an empty answer", page(sru_answer())),
    ("another album", page(sru_answer(marc_record("1", "Other Lights", "Vale, Oda")))),
    ("another artist", page(sru_answer(marc_record("1", "Harbour Lights", "Reed, Bo")))),
    (
        "another track count",
        page(sru_answer(marc_record("1", "Harbour Lights", "Vale, Oda", tracks=12))),
    ),
    (
        "two matching records",
        page(
            sru_answer(
                marc_record("1", "Harbour Lights", "Vale, Oda"),
                marc_record("2", "Harbour Lights", "Vale, Oda"),
            )
        ),
    ),
    ("malformed XML", page("<searchRetrieveResponse><records><record>")),
    (
        "an answer that declares entities",
        page('<!DOCTYPE x [<!ENTITY e "x">]><searchRetrieveResponse/>'),
    ),
    ("an answer that is not XML", page("{}", content_type="application/json")),
    ("a server error", page("", status=503)),
    ("too many requests", page("", status=429)),
    ("a slow reply that timed out", failed),
    ("an oversized reply the app refused", refused("The answer is larger than 5 MB.")),
    (
        "a redirect to an undeclared host",
        refused("The answer came from a host the plugin may not reach."),
    ),
    ("a reply too large to read", page("<a>" + "x" * 2_000_001 + "</a>")),
]


@pytest.mark.parametrize(("case", "answer"), NOTHING, ids=[case for case, _answer in NOTHING])
def test_without_one_matching_record_nothing_is_said_and_never_a_conflict(
    case: str, answer: Callable[[str], dict[str, Any]]
) -> None:
    results = run(FakeCatalogue(answer), ALBUM)
    assert results["proposals"] == [] and results["evidence"] == [], case


def test_too_many_requests_stops_the_lookups_for_the_rest_of_the_run() -> None:
    host = FakeCatalogue(page("", status=429))
    run(host, ALBUM)
    host.answer = page(ONE)
    assert run(host, [track("t1", album="Another Album")])["evidence"] == []
    assert len(host.fetched) == 1
    # A new run asks again.
    assert run(host, ALBUM, run_id="run-2")["proposals"]


def test_without_the_network_permission_nothing_is_asked() -> None:
    host = FakeCatalogue(page(ONE))
    results = run(host, ALBUM, granted=[])
    assert results == {"type": "results", "proposals": [], "findings": [], "evidence": []}
    assert host.fetched == [] and "not granted" in host.logs[0]


def test_answers_are_remembered_unless_the_option_says_otherwise() -> None:
    host = FakeCatalogue(page(ONE))
    run(host, ALBUM)
    assert run(host, ALBUM, run_id="run-2")["proposals"]
    assert len(host.fetched) == 1
    run(host, ALBUM, run_id="run-3", remember=False)
    assert len(host.fetched) == 2


def test_at_most_three_hundred_albums_are_remembered() -> None:
    host = FakeCatalogue(page(sru_answer()))
    for number in range(310):
        run(host, [track("t1", album=f"Invented Album {number}")])
    remembered = [key for key in host.store if key.startswith("catalogue:") and len(key) > 40]
    assert len(remembered) == 300 and len(host.store["catalogue:remembered"]) == 300


def test_an_album_split_in_parts_counts_its_tracks_from_the_tags() -> None:
    host = FakeCatalogue(page(ONE))
    results = run(host, ALBUM, album={"tracks": 3, "part": 1, "parts": 2})
    assert len(results["proposals"]) == 3  # track_total says 3


@pytest.mark.parametrize(
    ("extent", "count"), [("1 CD (3 Titel)", 3), ("1 CD (12 Tracks)", 12), ("1 CD", None)]
)
def test_the_track_count_also_comes_from_the_extent(extent: str, count: int | None) -> None:
    [record] = records(sru_answer(marc_record("9", "A", "B", tracks=None, extent=extent)))
    assert record.tracks == count


def test_the_answer_is_read_within_limits() -> None:
    many = sru_answer(*(marc_record(str(n), "Harbour Lights", "Vale, Oda") for n in range(15)))
    assert len(records(many)) == 10
    with pytest.raises(CatalogueAnswerError):
        records("x" * 2_000_001)
    with pytest.raises(CatalogueAnswerError):
        records("<a><b></a>")


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Vale, Oda", "Oda Vale", True),
        ("Oda Vale", "oda vale", True),
        ("Ódá Väle", "Oda Vale", True),
        ("Vale, Oda", "Bo Reed", False),
        ("", "", False),
    ],
)
def test_names_compare_without_case_accents_or_order(one: str, other: str, same: bool) -> None:
    assert same_name(one, other) is same


def test_matching_and_the_question() -> None:
    found = records(ONE)
    assert [record.id for record in matching(found, "harbour lights", "ODA VALE")] == ["1001"]
    assert matching(found, "Harbour Lights (Live)", "Oda Vale") == []
    url = query_url(HOST, 'Say "Yes"', "A\\B")
    # Quotes and backslashes in the album or the artist never change the question's shape.
    assert parse_qs(urlsplit(url).query)["query"][0] == 'tit="Say  Yes" and per="A B"'
