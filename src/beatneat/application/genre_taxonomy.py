"""Load the pinned, offline MusicBrainz subgenre graph shipped with the application."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import cache, lru_cache
from importlib import resources
from typing import TypeGuard
from uuid import UUID

from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_text import genre_key
from beatneat.domain.genre_values import genres_from_document

_SUBGENRE = "9d61bc67-fa39-4719-8025-ea056a5bd7e6"
_EXPORT_FILES = {"mb-genres.tsv", "mb-genre-relationships.tsv", "mb-provenance.txt"}


@dataclass(frozen=True, slots=True)
class GenreTaxonomy:
    hierarchy: GenreHierarchy
    snapshot: str
    archive_sha256: str | None
    sha256: str
    replication_sequence: int | None = None


def _canonical_id(value: object) -> str:
    if isinstance(value, str):
        try:
            if str(UUID(value)) == value:
                return value
        except ValueError:
            pass
    raise ValueError("The genre taxonomy contains an invalid MusicBrainz identifier.")


def _sha256(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _source_proof(source: Mapping[str, object], snapshot: str) -> tuple[str | None, int | None]:
    archive = source.get("archive_sha256")
    sequence = source.get("replication_sequence")
    if _sha256(archive) and sequence is None:
        return archive, None
    files = source.get("input_sha256")
    timestamp = source.get("snapshot_timestamp")
    if (
        archive is not None
        or source.get("source_schema") != 31
        or not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 1
        or not isinstance(files, dict)
        or files.keys() != _EXPORT_FILES
        or not all(_sha256(digest) for digest in files.values())
        or not isinstance(timestamp, str)
        or not timestamp.endswith("Z")
    ):
        raise ValueError("The genre taxonomy replication metadata is invalid.")
    try:
        stamp = datetime.fromisoformat(timestamp).strftime("%Y%m%d-%H%M%S")
    except ValueError as exc:
        raise ValueError("The genre taxonomy replication timestamp is invalid.") from exc
    if stamp != snapshot:
        raise ValueError("The genre taxonomy replication timestamp does not match the snapshot.")
    return None, sequence


def parse_genre_taxonomy(data: bytes) -> GenreTaxonomy:
    """Validate the bundled schema and identify the exact bytes used for this graph."""
    try:
        document = json.loads(data)
    except ValueError as exc:
        raise ValueError("The genre taxonomy contains invalid JSON.") from exc
    if (
        not isinstance(document, dict)
        or type(document.get("schema")) is not int
        or document["schema"] != 1
    ):
        raise ValueError("The genre taxonomy uses an unsupported schema.")
    source = document.get("source")
    if not isinstance(source, dict) or any(
        source.get(key) != value
        for key, value in {
            "name": "MusicBrainz",
            "publisher": "MetaBrainz Foundation",
            "license": "CC0-1.0",
            "relationship_uuid": _SUBGENRE,
        }.items()
    ):
        raise ValueError("The genre taxonomy has missing or unrecognized source information.")
    snapshot = source.get("snapshot")
    if not isinstance(snapshot, str) or re.fullmatch(r"[0-9]{8}-[0-9]{6}", snapshot) is None:
        raise ValueError("The genre taxonomy snapshot metadata is invalid.")
    archive_sha256, replication_sequence = _source_proof(source, snapshot)
    genres, edges = document.get("genres"), document.get("edges")
    if not isinstance(genres, list) or not genres or not isinstance(edges, list):
        raise ValueError("The genre taxonomy has an invalid graph.")
    names: dict[str, str] = {}
    for genre in genres:
        if not isinstance(genre, dict) or not isinstance(name := genre.get("name"), str):
            raise ValueError("The genre taxonomy contains an invalid genre name.")
        identifier = _canonical_id(genre.get("id"))
        if identifier in names:
            raise ValueError("The genre taxonomy repeats a MusicBrainz identifier.")
        names[identifier] = name
    relations: set[tuple[str, str]] = set()
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2:
            raise ValueError("The genre taxonomy contains an invalid subgenre relationship.")
        pair = (_canonical_id(edge[0]), _canonical_id(edge[1]))
        if pair in relations:
            raise ValueError("The genre taxonomy repeats a subgenre relationship.")
        relations.add(pair)
    return GenreTaxonomy(
        GenreHierarchy(names, relations),
        snapshot,
        archive_sha256,
        hashlib.sha256(data).hexdigest(),
        replication_sequence,
    )


@cache
def bundled_genre_taxonomy() -> GenreTaxonomy:
    """Prepare the graph on first use with no network access."""
    asset = resources.files("beatneat").joinpath("assets", "genre_hierarchy", "musicbrainz.json")
    try:
        data = asset.read_bytes()
    except OSError as exc:
        raise ValueError("The bundled genre taxonomy is unavailable.") from exc
    return parse_genre_taxonomy(data)


def _has_genre_from_branch(document: str | None, first: str | None, branch: str) -> bool:
    hierarchy = bundled_genre_taxonomy().hierarchy
    branch_key = genre_key(branch)
    return any(
        genre_key(name) == branch_key or hierarchy.is_strict_ancestor(branch, name)
        for name in genres_from_document(document, first)
    )


_repeat_genre_match = lru_cache(maxsize=512)(_has_genre_from_branch)


def playlist_genre_is(document: str | None, first: str | None, genre: str) -> bool:
    """Match one stored genre by name using the same fields as genre-branch rules."""
    key = genre_key(genre)
    return any(genre_key(name) == key for name in genres_from_document(document, first))


def playlist_genre_matches(document: str | None, first: str | None, branch: str) -> bool:
    """Use the same stored genre semantics in SQLite previews and Python selection."""
    match = (
        _repeat_genre_match
        if len(document or "") + len(first or "") <= 4_096
        else _has_genre_from_branch
    )
    return match(document, first, branch)
