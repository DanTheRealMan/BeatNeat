from __future__ import annotations

import hashlib
import json
import tarfile
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import pytest
from scripts.musicbrainz_genre_snapshot import main

ROCK = "00000000-0000-4000-8000-000000000001"
ALT = "00000000-0000-4000-8000-000000000002"
SHOEGAZE = "00000000-0000-4000-8000-000000000003"
SUBGENRE = "9d61bc67-fa39-4719-8025-ea056a5bd7e6"
STAMP = "20261121-002203"


def _archive(path: Path, *, problem: str = "") -> str:
    files = {
        "SCHEMA_SEQUENCE": "32\n" if problem == "schema" else "31\n",
        "mbdump/genre": (
            f"3\t{SHOEGAZE}\tshoegaze\t\t0\t2026-11-21\n"
            f"1\t{ROCK}\trock\t\t0\t2026-11-21\n"
            f"2\t{ALT}\talternative rock\t\t0\t2026-11-21\n"
        ),
        "mbdump/l_genre_genre": (
            "1\t6\t2\t3\t0\tnow\t0\t\t\n"
            "2\t6\t1\t2\t0\tnow\t0\t\t\n"
            f"3\t7\t3\t1\t0\tnow\t0\t\t\n4\t6\t1\t{99 if problem == 'endpoint' else 3}"
            "\t0\tnow\t0\t\t\n"
        ),
        "mbdump/link": (
            "6\t1095\t\\N\t\\N\t\\N\t\\N\t\\N\t\\N\t0\tnow\tf\n"
            f"7\t{1095 if problem == 'cycle' else 123}"
            "\t\\N\t\\N\t\\N\t\\N\t\\N\t\\N\t0\tnow\tf\n"
        ),
        "mbdump/link_type": (
            f"1095\t\\N\t0\t{SUBGENRE}\tgenre\t{'artist' if problem == 'type' else 'genre'}"
            "\tsubgenre\t\tsubgenres\tsubgenre of\thas subgenre\tnow\tf\tf\t0\t0\n"
        ),
        "mbdump/unrelated": "not part of the export\n",
    }
    with tarfile.open(path, "w:bz2") as archive:
        for name, content in files.items():
            data = content.encode()
            member = tarfile.TarInfo(name)
            if problem == "symlink" and name == "mbdump/genre":
                member.type = tarfile.SYMTYPE
                member.linkname = "../outside"
                archive.addfile(member)
                continue
            member.size = len(data)
            archive.addfile(member, BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _arguments(archive: Path, output: Path, checksum: str) -> list[str]:
    return [str(archive), str(output), "--snapshot", STAMP, "--sha256", checksum]


def test_extracts_exact_subgenre_direction_and_deterministic_provenance(tmp_path: Path) -> None:
    archive, first, second = (tmp_path / name for name in ("mbdump.tar.bz2", "a.json", "b.json"))
    checksum = _archive(archive)
    assert main(_arguments(archive, first, checksum)) == 0
    assert main(_arguments(archive, second, checksum)) == 0
    assert first.read_bytes() == second.read_bytes()
    document = json.loads(first.read_bytes())
    assert document["schema"] == 1
    assert document["source"]["license"] == "CC0-1.0"
    assert document["source"]["archive_sha256"] == checksum
    assert document["source"]["relationship_uuid"] == SUBGENRE
    assert document["genres"] == [
        {"id": ROCK, "name": "rock"},
        {"id": ALT, "name": "alternative rock"},
        {"id": SHOEGAZE, "name": "shoegaze"},
    ]
    assert document["edges"] == [[ROCK, ALT], [ROCK, SHOEGAZE], [ALT, SHOEGAZE]]


@pytest.mark.parametrize(
    "problem", ["checksum", "schema", "cycle", "type", "endpoint", "symlink", "exists"]
)
def test_invalid_input_leaves_output_alone(tmp_path: Path, problem: str) -> None:
    archive = tmp_path / "mbdump.tar.bz2"
    output = tmp_path / "output.json"
    checksum = _archive(archive, problem=problem)
    if problem == "exists":
        output.write_bytes(b"already exists")
    if problem == "checksum":
        checksum = "0" * 64
    with pytest.raises(SystemExit) as error:
        main(_arguments(archive, output, checksum))
    assert error.value.code == 2
    if problem == "exists":
        assert output.read_bytes() == b"already exists"
    else:
        assert not output.exists()


def test_packaged_snapshot_has_verified_provenance_and_parent_to_child_links() -> None:
    directory = files("beatneat").joinpath("assets", "genre_hierarchy")
    document = json.loads(directory.joinpath("musicbrainz.json").read_text(encoding="utf-8"))
    assert document["schema"] == 1
    assert document["source"]["snapshot"] == "20261124-040049"
    assert document["source"]["license"] == "CC0-1.0"
    assert document["source"]["replication_sequence"] == 190741
    relationships_hash = "93d02ba6345d74e0e5a8cc283456fa510911944eeae2304c7de1c68638f180ac"
    assert document["source"]["input_sha256"] == {
        "mb-genres.tsv": "e0787c3501696578a98d23df7526060933f53236be599046fe9b05dde23212ac",
        "mb-genre-relationships.tsv": relationships_hash,
        "mb-provenance.txt": "fde1c5a4672d4b9e5e0901045a8c0273347f56c3aa782e36e253a14162573c6c",
    }
    assert document["source"]["relationship_uuid"] == SUBGENRE
    assert directory.joinpath("CC0-1.0.txt").is_file()
    assert len(document["genres"]) == 2227
    assert len(document["edges"]) == 1606

    names = {node["id"]: node["name"] for node in document["genres"]}
    rock = "0e3fc579-2d24-4f20-9dae-736e1ec78798"
    alternative = "ceeaa283-5d7b-4202-8d1d-e25d116b2a18"
    shoegaze = "a4012b2e-5c27-4f81-8781-9ae5998d882c"
    assert [names[genre] for genre in (rock, alternative, shoegaze)] == [
        "rock",
        "alternative rock",
        "shoegaze",
    ]
    assert [rock, alternative] in document["edges"]
    assert [alternative, shoegaze] in document["edges"]
    assert [alternative, rock] not in document["edges"]


def _table_export(directory: Path, *, extra_relationship: str = "") -> list[Path]:
    files = [
        directory / "mb-genres.tsv",
        directory / "mb-genre-relationships.tsv",
        directory / "mb-provenance.txt",
    ]
    files[0].write_text(
        f"{SHOEGAZE}\tshoegaze\t\n{ROCK}\trock\tleave out the comment\n{ALT}\talternative rock\t\n",
        encoding="utf-8",
    )
    files[1].write_text(
        f"subgenre\t{ALT}\talternative rock\t{SHOEGAZE}\tshoegaze\n"
        f"fusion of\t{SHOEGAZE}\tshoegaze\t{ROCK}\trock\n"
        f"subgenre\t{ROCK}\trock\t{ALT}\talternative rock\n"
        f"influenced by\t{ROCK}\trock\t{SHOEGAZE}\tshoegaze\n" + extra_relationship,
        encoding="utf-8",
    )
    files[2].write_text("31|190741|2026-11-24 04:00:49.986948+00\n", encoding="utf-8")
    return files


def test_table_export_keeps_only_direct_subgenres_and_records_input_hashes(tmp_path: Path) -> None:
    inputs = _table_export(tmp_path)
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    assert main([str(tmp_path), str(first), "--table-export"]) == 0
    assert main([str(tmp_path), str(second), "--table-export"]) == 0
    assert first.read_bytes() == second.read_bytes()
    assert b"leave out the comment" not in first.read_bytes()
    document = json.loads(first.read_bytes())
    assert document["edges"] == [[ROCK, ALT], [ALT, SHOEGAZE]]
    assert document["source"]["snapshot"] == "20261124-040049"
    assert document["source"]["snapshot_timestamp"] == "2026-11-24T04:00:49.986948Z"
    assert document["source"]["source_schema"] == 31
    assert document["source"]["replication_sequence"] == 190741
    assert document["source"]["input_sha256"] == {
        item.name: hashlib.sha256(item.read_bytes()).hexdigest() for item in inputs
    }


@pytest.mark.parametrize(
    ("relationship", "reason"),
    [
        (f"subgenre\t{ROCK}\trock\t{ALT}\talternative rock\n", "duplicated"),
        (f"subgenre\t{SHOEGAZE}\tshoegaze\t{ROCK}\trock\n", "cycle"),
        (f"subgenre\t{ROCK}\tdifferent name\t{SHOEGAZE}\tshoegaze\n", "endpoint"),
    ],
    ids=("duplicate", "cycle", "wrong endpoint name"),
)
def test_invalid_table_export_never_creates_a_graph(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], relationship: str, reason: str
) -> None:
    _table_export(tmp_path, extra_relationship=relationship)
    output = tmp_path / "output.json"
    with pytest.raises(SystemExit) as error:
        main([str(tmp_path), str(output), "--table-export"])
    assert error.value.code == 2
    assert not output.exists()
    assert reason in capsys.readouterr().err
