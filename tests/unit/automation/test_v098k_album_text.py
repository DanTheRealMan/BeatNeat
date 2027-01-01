"""0.9.8 (part K): albums that no database knows.

Paste a track list (``library.tags.track_list.preview``, written by ``library.tags.apply``) and
Copy album details (``library.tags.album_details.preview`` / ``.execute``): exact previews with
old and new values, one confirmation, verified backups and Undo, the same on every interface.
Synthetic library in temporary folders only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TCON, TDRC, TIT2, TPE1, TPUB, TRCK
from tests.unit.automation.cover_facts_support import picture, set_cover, track

from beatneat.application import album_index
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

TRACK_LIST = "library.tags.track_list.preview"
DETAILS = "library.tags.album_details.preview"
DETAILS_EXECUTE = "library.tags.album_details.execute"
COVER = picture(400, seed=3)
OTHER = picture(300, seed=9)


def _bare(path: Path) -> Path:
    """A song of an unknown recording: a title and an artist, nothing else."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Unknown"]))
    tags.add(TPE1(encoding=3, text=["Juniper Vale"]))
    path.write_bytes(b"")
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=120, kbps=128))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    music = tmp_path / "Music"
    album = music / "Pier Tapes"
    paths = {
        "first": _bare(album / "gd01t01.mp3"),
        "second": _bare(album / "gd01t02.mp3"),
        "third": _bare(album / "gd01t03.mp3"),
        "source": track(
            music / "Harbor Lights" / "01 Opening.mp3",
            title="Opening",
            album="Harbor Lights",
            album_artist="Juniper Vale",
            cover=COVER,
        ),
    }
    tags = ID3(paths["source"])
    tags.add(TDRC(encoding=3, text=["1999-05-08"]))
    tags.add(TCON(encoding=3, text=["Live Performance"]))
    tags.add(TPUB(encoding=3, text=["Example Records"]))
    tags.add(TRCK(encoding=3, text=["1/9"]))
    tags.save(paths["source"], v2_version=3)
    set_cover(paths["second"], OTHER)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {
                "tag_editor_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(tmp_path / "recovery"),
            }
        )
        album_index.clear_album_caches()
        yield service, paths
    finally:
        service.close()
        album_index.clear_album_caches()


def _ref(service: AutomationService, path: Path) -> dict[str, Any]:
    return {"inventory_id": service.get_inventory(path)["id"], "path": str(path)}


def _changes(item: dict[str, Any]) -> dict[str, tuple[list[str], list[str]]]:
    return {change["field"]: (change["before"], change["after"]) for change in item["changes"]}


def _by_path(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {Path(item["path"]).name: item for item in document["items"]}


def _tags(path: Path) -> dict[str, list[str]]:
    tags = ID3(path)
    return {key: [str(value) for value in tags[key].text] for key in tags if key[:4] != "APIC"}


def _cover(path: Path) -> bytes | None:
    found = read_media_embedded_front_cover(path)
    return None if found is None else bytes(found.data)


# -- Paste a track list ---------------------------------------------------------------------


def test_a_pasted_list_pairs_by_file_number_and_writes_with_one_undo(library) -> None:
    service, paths = library
    songs = [paths["third"], paths["first"], paths["second"]]
    before = {path: path.read_bytes() for path in songs}
    preview = service.invoke(
        TRACK_LIST,
        {
            "tracks": [_ref(service, path) for path in songs],
            "text": "Tracklist\n1. Early Light 0:03\n2. Night Drive\n3. Harbor (0:03)",
            "album_fields": {
                "album": "Live at the Pier",
                "album_artist": "Juniper Vale",
                "date": "1977-05-08",
                "disc_number": 1,
                "disc_total": 2,
            },
        },
    )
    assert preview["status"] == "ready", preview
    assert preview["selection_count"] == 3 and preview["write_count"] == 3
    assert preview["skipped_lines"] == [1] and preview["track_total"] == 3
    assert [entry["title"] for entry in preview["entries"]] == [
        "Early Light",
        "Night Drive",
        "Harbor",
    ]
    pairs = {Path(pair["path"]).name: (pair["line"], pair["how"]) for pair in preview["pairs"]}
    assert pairs == {
        "gd01t01.mp3": (1, "file_name"),
        "gd01t02.mp3": (2, "file_name"),
        "gd01t03.mp3": (3, "file_name"),
    }
    first = _changes(_by_path(preview)["gd01t01.mp3"])
    assert first["title"] == (["Unknown"], ["Early Light"])
    assert first["track_number"] == ([], ["1"]) and first["track_total"] == ([], ["3"])
    assert first["album"] == ([], ["Live at the Pier"])
    assert first["album_artist"] == ([], ["Juniper Vale"])
    assert first["date"] == ([], ["1977-05-08"])
    assert first["disc_number"] == ([], ["1"]) and first["disc_total"] == ([], ["2"])
    assert all(path.read_bytes() == before[path] for path in songs)

    result = service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    assert result["status"] == "written" and result["written"] == 3
    written = _tags(paths["second"])
    assert written["TIT2"] == ["Night Drive"] and written["TRCK"] == ["2/3"]
    assert written["TALB"] == ["Live at the Pier"] and written["TPOS"] == ["1/2"]
    with pytest.raises(ValueError, match=r"already confirmed|new tag preview"):
        service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})

    service.invoke("library.tags.undo", {"operation_id": result["operation_id"]})
    assert all(path.read_bytes() == before[path] for path in songs)


def test_the_persons_pairs_win_and_a_song_without_a_line_stays_as_it_is(library) -> None:
    service, paths = library
    first, second = _ref(service, paths["first"]), _ref(service, paths["second"])
    before = paths["second"].read_bytes()
    preview = service.invoke(
        TRACK_LIST,
        {
            "tracks": [first, second],
            "entries": [
                {"number": 1, "title": "Early Light", "artist": "River Band"},
                {"number": 2, "title": "Night Drive"},
            ],
            "matches": [
                {"inventory_id": first["inventory_id"], "line": 2},
                {"inventory_id": second["inventory_id"], "line": None},
            ],
            "fields": ["title", "artist"],
        },
    )
    assert preview["status"] == "ready" and preview["write_count"] == 1
    assert preview["unpaired_lines"] == [1]
    (item,) = preview["items"]
    assert Path(item["path"]).name == "gd01t01.mp3"
    assert _changes(item) == {"title": (["Unknown"], ["Night Drive"])}
    service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    assert paths["second"].read_bytes() == before


def test_the_list_needs_the_tag_editor_and_reads_nothing_it_cannot_pair(library) -> None:
    service, paths = library
    request = {"tracks": [_ref(service, paths["first"])], "text": "5. Jam\n6. Jam"}
    unpaired = service.invoke(TRACK_LIST, request)
    assert unpaired["status"] == "no_changes" and unpaired["write_count"] == 0
    assert unpaired["pairs"][0]["line"] is None and "confirmation_id" not in unpaired
    service.update_settings({"tag_editor_enabled": False})
    with pytest.raises(ValueError, match="tag editor is off"):
        service.invoke(TRACK_LIST, {**request, "text": "1. Jam"})


@pytest.mark.allow_loopback
@pytest.mark.parametrize("transport", ["http", "mcp", "cli"])
def test_every_interface_previews_the_same_track_list(
    library, transport: str, tmp_path: Path, monkeypatch, capsys
) -> None:
    service, paths = library
    request = {"tracks": [_ref(service, paths["third"])], "text": "3. Harbor"}
    if transport == "http":
        token = "synthetic-track-list"
        with TestClient(create_api_app(service, api_token=token)) as client:
            response = client.post(
                "/v1/library/tags/track-list/preview",
                json=request,
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200, response.json()
        document = response.json()
    elif transport == "mcp":

        async def call() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as client:
                reply = await client.call_tool("library_tags_track_list_preview", request)
                assert not reply.is_error, reply
                return json.loads(getattr(reply.content[0], "text", ""))

        document = asyncio.run(call())
    else:
        request_file = tmp_path / "track-list.json"
        request_file.write_text(json.dumps(request), encoding="utf-8")
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: service.paths))
        capsys.readouterr()
        assert main(["automation", "call", TRACK_LIST, "--input-file", str(request_file)]) == 0
        document = json.loads(capsys.readouterr().out)
    assert document["status"] == "ready"
    assert _changes(document["items"][0])["title"] == (["Unknown"], ["Harbor"])


# -- Copy album details ---------------------------------------------------------------------


def test_copy_album_details_shows_old_and_new_and_writes_tags_and_cover(library) -> None:
    service, paths = library
    targets = [paths["first"], paths["second"]]
    before = {path: path.read_bytes() for path in targets}
    preview = service.invoke(
        DETAILS,
        {
            "source": _ref(service, paths["source"]),
            "tracks": [_ref(service, path) for path in targets],
            "fields": ["album", "album_artist", "date", "genre", "publisher", "cover"],
        },
    )
    assert preview["status"] == "ready", preview
    assert preview["source"]["values"]["genre"] == ["Live Performance"]
    changes = _changes(_by_path(preview)["gd01t02.mp3"])
    assert changes["album"] == ([], ["Harbor Lights"])
    assert changes["publisher"] == ([], ["Example Records"])
    assert changes["date"] == ([], ["1999-05-08"])
    covers = {Path(row["path"]).name: row for row in preview["cover"]["items"]}
    assert covers["gd01t01.mp3"]["before"] is None
    assert covers["gd01t02.mp3"]["before"]["width"] == 300
    assert covers["gd01t02.mp3"]["after"]["width"] == 400
    assert preview["cover"]["sha256"] == hashlib.sha256(COVER).hexdigest()
    assert preview["cover"]["selection_reason"] == "manual"
    assert preview["cover"]["release_id"]
    assert all(path.read_bytes() == before[path] for path in targets)

    result = service.invoke(DETAILS_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert result["status"] == "written", result
    assert result["tags"]["written"] == 2 and result["cover"]["written"] == 2
    assert result["cover"]["release_id"] == preview["cover"]["release_id"]
    assert result["cover"]["selection_reason"] == "manual"
    assert _tags(paths["first"])["TALB"] == ["Harbor Lights"]
    assert _cover(paths["first"]) == COVER and _cover(paths["second"]) == COVER
    with pytest.raises(ValueError, match="preview"):
        service.invoke(DETAILS_EXECUTE, {"confirmation_id": preview["confirmation_id"]})

    for operation in result["cover"]["undo"]["operation_ids"]:
        service.invoke("artwork.undo", {"operation_id": operation})
    service.invoke("library.tags.undo", {"operation_id": result["tags"]["operation_id"]})
    assert all(path.read_bytes() == before[path] for path in targets)


def test_an_empty_field_on_the_source_is_skipped_never_cleared(library) -> None:
    service, paths = library
    preview = service.invoke(
        DETAILS,
        {
            "source": _ref(service, paths["first"]),
            "tracks": [_ref(service, paths["source"])],
            "fields": ["album", "genre", "cover"],
        },
    )
    assert preview["status"] == "no_changes"
    assert {row["field"] for row in preview["skipped_fields"]} == {"album", "genre", "cover"}
    assert "confirmation_id" not in preview


def test_a_cover_that_changed_after_the_preview_is_not_written(library) -> None:
    service, paths = library
    preview = service.invoke(
        DETAILS,
        {
            "source": _ref(service, paths["source"]),
            "tracks": [_ref(service, paths["first"])],
            "fields": ["cover"],
        },
    )
    assert preview["status"] == "ready" and preview["write_count"] == 0
    set_cover(paths["source"], OTHER)
    before = paths["first"].read_bytes()
    with pytest.raises(ValueError, match="changed"):
        service.invoke(DETAILS_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert paths["first"].read_bytes() == before


def test_copy_refuses_the_source_among_the_targets_and_a_cover_without_embedding(library) -> None:
    service, paths = library
    source = _ref(service, paths["source"])
    with pytest.raises(ValueError, match="copy from"):
        service.invoke(DETAILS, {"source": source, "tracks": [source], "fields": ["album"]})
    service.update_settings({"embed_artwork": False})
    with pytest.raises(ValueError, match="artwork embedding"):
        service.invoke(
            DETAILS,
            {"source": source, "tracks": [_ref(service, paths["first"])], "fields": ["cover"]},
        )


# -- review fixes ---------------------------------------------------------------------------


def test_disc_folders_write_each_disc_its_own_numbers_and_total(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    songs = [
        _bare(music / "Pier Tapes" / "CD1" / "01.mp3"),
        _bare(music / "Pier Tapes" / "CD1" / "02.mp3"),
        _bare(music / "Pier Tapes" / "CD2" / "01.mp3"),
    ]
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {"tag_editor_enabled": True, "backup_directory": str(tmp_path / "recovery")}
        )
        preview = service.invoke(
            TRACK_LIST,
            {
                "tracks": [_ref(service, path) for path in reversed(songs)],
                "text": "1-01 Alpha\n1-02 Beta\n2-01 Gamma",
            },
        )
    finally:
        service.close()
    assert preview["status"] == "ready" and preview["track_total"] is None
    changes = {
        str(Path(item["path"]).relative_to(music / "Pier Tapes")): _changes(item)
        for item in preview["items"]
    }
    expected = {
        str(Path("CD1") / "01.mp3"): ("Alpha", "1", "2", "1"),
        str(Path("CD1") / "02.mp3"): ("Beta", "2", "2", "1"),
        str(Path("CD2") / "01.mp3"): ("Gamma", "1", "1", "2"),
    }
    for name, (title, number, total, disc) in expected.items():
        found = changes[name]
        assert found["title"][1] == [title]
        assert (found["track_number"][1], found["track_total"][1]) == ([number], [total])
        assert found["disc_number"][1] == [disc]


def test_copy_details_names_the_undo_order_and_undoes_in_it(library) -> None:
    service, paths = library
    targets = [paths["first"], paths["second"]]
    before = {path: path.read_bytes() for path in targets}
    preview = service.invoke(
        DETAILS,
        {
            "source": _ref(service, paths["source"]),
            "tracks": [_ref(service, path) for path in targets],
            "fields": ["album", "cover"],
        },
    )
    result = service.invoke(DETAILS_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    order = result["undo_order"]
    assert [step["operation"] for step in order] == ["artwork.undo"] * 2 + ["library.tags.undo"]
    assert order[-1]["operation_id"] == result["tags"]["operation_id"]
    # The tags first finds files the covers changed: refused, nothing restored.
    with pytest.raises(MetadataMutationError, match="changed since Apply"):
        service.invoke("library.tags.undo", {"operation_id": result["tags"]["operation_id"]})
    for step in order:
        service.invoke(step["operation"], {"operation_id": step["operation_id"]})
    assert all(path.read_bytes() == before[path] for path in targets)


@pytest.fixture
def covers(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    music = tmp_path / "Music"
    paths = {
        "first": _bare(music / "Pier Tapes" / "gd01t01.mp3"),
        "big": track(
            music / "Harbor Lights" / "01 Opening.mp3",
            title="Opening",
            album="Harbor Lights",
            cover=picture(900, seed=4),
        ),
        "bad": track(
            music / "Harbor Lights" / "02 Bad.mp3",
            title="Bad",
            album="Harbor Lights",
            cover=b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"not a picture" * 8,
        ),
    }
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {
                "tag_editor_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(tmp_path / "recovery"),
                "artwork_max_dimension": 500,
            }
        )
        album_index.clear_album_caches()
        yield service, paths
    finally:
        service.close()
        album_index.clear_album_caches()


def test_the_preview_shows_the_cover_as_written_and_then_finds_it_unchanged(covers) -> None:
    service, paths = covers
    request = {
        "source": _ref(service, paths["big"]),
        "tracks": [_ref(service, paths["first"])],
        "fields": ["cover"],
    }
    preview = service.invoke(DETAILS, request)
    after = preview["cover"]["items"][0]["after"]
    assert (after["width"], after["height"]) == (500, 500)
    assert preview["cover"]["width"] == 900
    service.invoke(DETAILS_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    written = _cover(paths["first"])
    assert written is not None and hashlib.sha256(written).hexdigest() == after["sha256"]
    again = service.invoke(DETAILS, {**request, "tracks": [_ref(service, paths["first"])]})
    assert again["status"] == "no_changes" and len(again["cover"]["unchanged"]) == 1


def test_a_cover_the_write_would_refuse_refuses_the_preview(covers, monkeypatch) -> None:
    service, paths = covers
    before = paths["first"].read_bytes()
    request = {
        "source": _ref(service, paths["bad"]),
        "tracks": [_ref(service, paths["first"])],
        "fields": ["album", "cover"],
    }
    refused = service.invoke(DETAILS, request)
    assert refused["status"] == "refused" and "confirmation_id" not in refused
    assert "decoded" in refused["cover"]["refusals"][0]["reason"]

    def needs_trim(path: Path) -> None:
        raise ValueError(f"Repair the truncated final frame first: {path.name}.")

    monkeypatch.setattr(service, "_refuse_artwork_source_repair", needs_trim)
    trimmed = service.invoke(DETAILS, {**request, "source": _ref(service, paths["big"])})
    assert trimmed["status"] == "refused"
    assert "truncated final frame" in trimmed["cover"]["refusals"][0]["reason"]
    assert paths["first"].read_bytes() == before


def test_a_format_without_covers_is_refused_before_any_write(covers) -> None:
    from beatneat.automation.album_details import _written_cover

    service, _paths = covers
    with pytest.raises(ValueError, match="cannot hold a cover"):
        _written_cover(
            service, {}, picture(100), "image/jpeg", Path("Song.webm"), service._settings()
        )
