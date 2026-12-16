"""Generate an offline genre graph from MusicBrainz core data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tarfile
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO
from uuid import UUID

SUBGENRE_TYPE_ID = 1095
SUBGENRE_UUID = "9d61bc67-fa39-4719-8025-ea056a5bd7e6"
SOURCE_SCHEMA = b"31"
SOURCE_ROOT = "https://ftp.musicbrainz.org/pub/musicbrainz/data/fullexport"
MAX_ROW_BYTES = 1_048_576
MAX_GENRE_ROWS = 100_000
MAX_TABLE_BYTES = 32 * 1024 * 1024
TABLE_EXPORT_FILES = ("mb-genres.tsv", "mb-genre-relationships.tsv", "mb-provenance.txt")
SOURCE = {
    "name": "MusicBrainz",
    "publisher": "MetaBrainz Foundation",
    "license": "CC0-1.0",
    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
    "relationship_uuid": SUBGENRE_UUID,
}
MEMBERS = frozenset(
    {
        "SCHEMA_SEQUENCE",
        "mbdump/genre",
        "mbdump/l_genre_genre",
        "mbdump/link",
        "mbdump/link_type",
    }
)


def _rows(member: IO[bytes], columns: int) -> Iterator[list[bytes]]:
    while line := member.readline(MAX_ROW_BYTES + 1):
        if len(line) > MAX_ROW_BYTES or not line.endswith(b"\n"):
            raise ValueError("MusicBrainz export contains an oversized or incomplete row.")
        fields = line[:-1].removesuffix(b"\r").split(b"\t")
        if len(fields) != columns:
            raise ValueError("Unexpected column count in the MusicBrainz schema 31 export.")
        yield fields


def _genres(member: IO[bytes]) -> dict[int, tuple[str, str]]:
    genres: dict[int, tuple[str, str]] = {}
    mbids: set[str] = set()
    for row in _rows(member, 6):
        genre_id = int(row[0])
        mbid = str(UUID(row[1].decode("ascii")))
        # In PostgreSQL COPY text, a literal backslash is itself escaped.
        if re.fullmatch(rb"(?:[^\\]|\\\\)+", row[2]) is None:
            raise ValueError(f"Genre {mbid} has a name containing an unsupported COPY escape.")
        name = row[2].replace(b"\\\\", b"\\").decode("utf-8")
        if not name.strip() or any(ord(character) < 32 for character in name):
            raise ValueError(f"Genre {mbid} has an invalid name.")
        if genre_id <= 0 or genre_id in genres or mbid in mbids:
            raise ValueError("MusicBrainz genre identifiers must be positive and unique.")
        genres[genre_id] = mbid, name
        mbids.add(mbid)
        if len(genres) > MAX_GENRE_ROWS:
            raise ValueError("MusicBrainz genre table exceeds the safety limit.")
    return genres


def _relationships(member: IO[bytes]) -> list[tuple[int, int, int]]:
    edges = []
    for row in _rows(member, 9):
        edges.append((int(row[1]), int(row[2]), int(row[3])))
        if len(edges) > MAX_GENRE_ROWS:
            raise ValueError("MusicBrainz genre relationships exceed the safety limit.")
    return edges


def _links(member: IO[bytes], expected: set[int]) -> set[int]:
    found: dict[int, bool] = {}
    for row in _rows(member, 11):
        link_id = int(row[0])
        if link_id not in expected:
            continue
        if link_id in found or row[10] not in {b"t", b"f"}:
            raise ValueError("Invalid reference in the MusicBrainz link table.")
        found[link_id] = int(row[1]) == SUBGENRE_TYPE_ID and row[10] == b"f"
    if found.keys() != expected:
        raise ValueError("A MusicBrainz genre relationship refers to a missing link.")
    return {link_id for link_id, is_subgenre in found.items() if is_subgenre}


def _validate_link_type(member: IO[bytes]) -> None:
    expected_uuid = SUBGENRE_UUID.encode("ascii")
    found = False
    for row in _rows(member, 16):
        type_id = int(row[0])
        if type_id != SUBGENRE_TYPE_ID and row[3] != expected_uuid:
            continue
        if (
            found
            or type_id != SUBGENRE_TYPE_ID
            or row[3:6] != [expected_uuid, b"genre", b"genre"]
            or row[12] != b"f"
        ):
            raise ValueError("The MusicBrainz Subgenre relationship type has changed.")
        found = True
    if not found:
        raise ValueError("The export must contain the MusicBrainz Subgenre relationship type.")


def _graph(
    genres: dict[int, tuple[str, str]], relationships: list[tuple[int, int, int]], links: set[int]
) -> tuple[list[dict[str, str]], list[tuple[str, str]]]:
    try:
        return _ordered_graph(
            dict(genres.values()),
            (
                (genres[parent][0], genres[child][0])
                for link, parent, child in relationships
                if link in links
            ),
        )
    except KeyError as error:
        raise ValueError("A MusicBrainz subgenre has an unknown genre endpoint.") from error


def _ordered_graph(
    genres: Mapping[str, str], relationships: Iterable[tuple[str, str]]
) -> tuple[list[dict[str, str]], list[tuple[str, str]]]:
    edges: set[tuple[str, str]] = set()
    outgoing: dict[str, list[str]] = defaultdict(list)
    incoming = dict.fromkeys(genres, 0)
    for parent, child in relationships:
        pair = parent, child
        if parent == child or pair in edges:
            raise ValueError("A MusicBrainz subgenre edge is duplicated or points to itself.")
        edges.add(pair)
        outgoing[pair[0]].append(pair[1])
        incoming[pair[1]] += 1
    if not edges:
        raise ValueError("The MusicBrainz export contains no active subgenre edges.")
    ready = deque(mbid for mbid, count in incoming.items() if not count)
    visited = 0
    while ready:
        parent_id = ready.popleft()
        visited += 1
        for child_id in outgoing[parent_id]:
            incoming[child_id] -= 1
            if not incoming[child_id]:
                ready.append(child_id)
    if visited != len(genres):
        raise ValueError("MusicBrainz subgenre relationships contain a cycle.")
    return [{"id": mbid, "name": name} for mbid, name in sorted(genres.items())], sorted(edges)


def extract(path: Path, snapshot: str, checksum: str) -> dict[str, object]:
    if re.fullmatch(r"[0-9]{8}-[0-9]{6}", snapshot) is None:
        raise ValueError("Specify the dated MusicBrainz export as YYYYMMDD-HHMMSS.")
    datetime.strptime(snapshot, "%Y%m%d-%H%M%S")
    if re.fullmatch(r"[0-9a-fA-F]{64}", checksum) is None:
        raise ValueError("Specify the official SHA-256 as 64 hexadecimal digits.")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != checksum.lower():
            raise ValueError("The archive does not match the supplied SHA-256.")
        source.seek(0)
        genres: dict[int, tuple[str, str]] = {}
        relationships: list[tuple[int, int, int]] = []
        links: set[int] = set()
        seen: set[str] = set()
        with tarfile.open(fileobj=source, mode="r|bz2") as archive:
            for entry in archive:
                name = entry.name.removeprefix("./")
                if name not in MEMBERS:
                    continue
                if name in seen or not entry.isreg():
                    raise ValueError(f"The archive member {name} must be a single regular file.")
                member = archive.extractfile(entry)
                if member is None:
                    raise ValueError(f"The archive member {name} could not be read.")
                seen.add(name)
                with member:
                    if name == "SCHEMA_SEQUENCE":
                        if entry.size > 16 or member.read(16).strip() != SOURCE_SCHEMA:
                            raise ValueError("Expected MusicBrainz database schema 31.")
                    elif name == "mbdump/genre":
                        genres = _genres(member)
                    elif name == "mbdump/l_genre_genre":
                        relationships = _relationships(member)
                    elif name == "mbdump/link":
                        if "mbdump/l_genre_genre" not in seen:
                            raise ValueError("Expected MusicBrainz core archive member order.")
                        links = _links(member, {link for link, _, _ in relationships})
                    else:
                        _validate_link_type(member)
                if seen == MEMBERS:
                    break
    if missing := MEMBERS - seen:
        raise ValueError(f"The archive is missing {', '.join(sorted(missing))}.")
    nodes, edges = _graph(genres, relationships, links)
    return {
        "schema": 1,
        "source": {
            **SOURCE,
            "snapshot": snapshot,
            "archive_url": f"{SOURCE_ROOT}/{snapshot}/mbdump.tar.bz2",
            "archive_sha256": checksum.lower(),
        },
        "genres": nodes,
        "edges": edges,
    }


def _read_table(directory: Path, name: str) -> bytes:
    with (directory / name).open("rb") as stream:
        content = stream.read(MAX_TABLE_BYTES + 1)
    if len(content) > MAX_TABLE_BYTES:
        raise ValueError(f"MusicBrainz table export {name} exceeds the safety limit.")
    return content


def _table_genres(content: bytes) -> dict[str, str]:
    genres: dict[str, str] = {}
    for row in _rows(BytesIO(content), 3):
        mbid = str(UUID(row[0].decode("ascii")))
        name = row[1].decode("utf-8")
        if not name.strip() or not name.isprintable():
            raise ValueError(f"Genre {mbid} has an invalid name.")
        if mbid in genres:
            raise ValueError("MusicBrainz genre identifiers must be unique.")
        genres[mbid] = name
        if len(genres) > MAX_GENRE_ROWS:
            raise ValueError("MusicBrainz genre table exceeds the safety limit.")
    return genres


def _table_subgenres(content: bytes, genres: Mapping[str, str]) -> Iterator[tuple[str, str]]:
    for count, row in enumerate(_rows(BytesIO(content), 5), 1):
        if count > MAX_GENRE_ROWS:
            raise ValueError("MusicBrainz genre relationships exceed the safety limit.")
        if row[0] != b"subgenre":
            continue
        parent = str(UUID(row[1].decode("ascii")))
        child = str(UUID(row[3].decode("ascii")))
        if genres.get(parent) != row[2].decode("utf-8") or genres.get(child) != row[4].decode(
            "utf-8"
        ):
            raise ValueError("A MusicBrainz subgenre endpoint differs from the genre table.")
        yield parent, child


def extract_table_export(directory: Path) -> dict[str, object]:
    """Build a graph from the supplied CC0 TSV export and its replication provenance."""
    inputs = {name: _read_table(directory, name) for name in TABLE_EXPORT_FILES}
    schema, sequence_text, timestamp = inputs["mb-provenance.txt"].strip().split(b"|")
    sequence = int(sequence_text)
    stamp = datetime.fromisoformat(timestamp.decode("ascii"))
    if schema != SOURCE_SCHEMA or sequence < 1 or stamp.utcoffset() is None:
        raise ValueError(
            "Expected MusicBrainz schema 31, replication sequence and zoned timestamp."
        )
    stamp = stamp.astimezone(UTC)

    genres = _table_genres(inputs["mb-genres.tsv"])
    nodes, edges = _ordered_graph(
        genres, _table_subgenres(inputs["mb-genre-relationships.tsv"], genres)
    )
    return {
        "schema": 1,
        "source": {
            **SOURCE,
            "snapshot": stamp.strftime("%Y%m%d-%H%M%S"),
            "snapshot_timestamp": stamp.isoformat().replace("+00:00", "Z"),
            "source_schema": int(schema),
            "replication_sequence": sequence,
            "input_sha256": {
                name: hashlib.sha256(content).hexdigest() for name, content in inputs.items()
            },
        },
        "genres": nodes,
        "edges": edges,
    }


def _write_new(path: Path, document: dict[str, object]) -> None:
    contents = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(contents.encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
            output.close()
            os.link(temp, path)
        finally:
            output.close()
            temp.unlink()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="local MusicBrainz core archive or export directory"
    )
    parser.add_argument("output", type=Path, help="new JSON file in an existing local directory")
    parser.add_argument(
        "--table-export", action="store_true", help="read TSVs and replication provenance"
    )
    parser.add_argument("--snapshot", help="dated MusicBrainz core archive directory")
    parser.add_argument("--sha256", help="verified SHA-256 of the core archive")
    arguments = parser.parse_args(argv)
    try:
        if arguments.table_export:
            if arguments.snapshot is not None or arguments.sha256 is not None:
                parser.error("A table export supplies its own provenance and input hashes.")
            document = extract_table_export(arguments.source)
        else:
            if arguments.snapshot is None or arguments.sha256 is None:
                parser.error("A core archive requires --snapshot and --sha256.")
            document = extract(arguments.source, arguments.snapshot, arguments.sha256)
        _write_new(arguments.output, document)
    except (OSError, ValueError, tarfile.TarError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
