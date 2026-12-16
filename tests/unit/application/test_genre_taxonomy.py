"""Provenance and strict graph loading for the packaged MusicBrainz data."""

import hashlib
import json
from typing import Any

import pytest

from beatneat.application.genre_taxonomy import parse_genre_taxonomy

_ROCK = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
_ALTERNATIVE = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"


def _document() -> dict[str, Any]:
    return {
        "schema": 1,
        "source": {
            "name": "MusicBrainz",
            "publisher": "MetaBrainz Foundation",
            "license": "CC0-1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "snapshot": "20260102-123001",
            "archive_sha256": "a" * 64,
            "relationship_uuid": "9d61bc67-fa39-4719-8025-ea056a5bd7e6",
        },
        "genres": [{"id": _ROCK, "name": "Rock"}, {"id": _ALTERNATIVE, "name": "Alternative Rock"}],
        "edges": [[_ROCK, _ALTERNATIVE]],
    }


def test_the_packaged_document_loads_a_graph_and_exact_data_digest() -> None:
    asset = json.dumps(_document()).encode()
    graph = parse_genre_taxonomy(asset)

    assert graph.snapshot == "20260102-123001"
    assert graph.archive_sha256 == "a" * 64
    assert graph.sha256 == hashlib.sha256(asset).hexdigest()
    assert graph.hierarchy.specific_first(("Rock", "Alternative Rock")) == (
        "Alternative Rock",
        "Rock",
    )
    assert parse_genre_taxonomy(asset + b"\n").sha256 != graph.sha256


@pytest.mark.parametrize(
    "problem", ["schema", "license", "relationship", "duplicate", "missing", "cycles"]
)
def test_invalid_packaged_documents_are_refused(problem: str) -> None:
    document = _document()
    if problem == "schema":
        document["schema"] = 2
    elif problem == "license":
        document["source"]["license"] = "unknown"
    elif problem == "relationship":
        document["source"]["relationship_uuid"] = _ROCK
    elif problem == "duplicate":
        document["genres"].append(document["genres"][0])
    elif problem == "missing":
        document["genres"].pop()
    else:
        document["edges"].append([_ALTERNATIVE, _ROCK])

    with pytest.raises(ValueError, match=r"[Gg]enre"):
        parse_genre_taxonomy(json.dumps(document).encode())


def test_a_replication_export_binds_the_coordinators_three_input_digests() -> None:
    document = _document()
    source = document["source"]
    source.pop("archive_sha256")
    source.update(
        snapshot_timestamp="2026-01-02T12:30:01.123456Z",
        source_schema=31,
        replication_sequence=1234,
        input_sha256={
            "mb-genres.tsv": "a" * 64,
            "mb-genre-relationships.tsv": "b" * 64,
            "mb-provenance.txt": "c" * 64,
        },
    )
    asset = json.dumps(document).encode()
    graph = parse_genre_taxonomy(asset)
    assert graph.replication_sequence == 1234
    assert graph.archive_sha256 is None
    assert graph.sha256 == hashlib.sha256(asset).hexdigest()

    source["input_sha256"].pop("mb-provenance.txt")
    with pytest.raises(ValueError, match="replication"):
        parse_genre_taxonomy(json.dumps(document).encode())
