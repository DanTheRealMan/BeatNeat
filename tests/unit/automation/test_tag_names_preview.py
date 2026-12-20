"""File and folder patterns prepare exact, reversible tag batches."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TDRC, TPE1

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import tag_editor, tag_editor_batches
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.domain.tag_names import TagNameNoMatch, TagNamePattern

_PREVIEW = "library.tags.names.preview"
_APPLY = "library.tags.apply"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    root = tmp_path / "Music"
    paths = {
        "first": root / "River Band - Early Light.mp3",
        "second": root / "River Band - Night Drive.mp3",
        "unmatched": root / "No separator.mp3",
        "ambiguous": root / "North - South - East.mp3",
        "numbered": root / "Archive" / "Example Artist" / "Example Album" / "07. Morning Blue.mp3",
        "shallow": root / "Orphan Album" / "08. Harbor.mp3",
        "year": root / "Best Of (1999)" / "Example Song.mp3",
        "bad_year": root / "Hits (Remastered)" / "Another Song.mp3",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        tag = ID3()
        if path not in (paths["year"], paths["bad_year"]):
            tag.add(TDRC(encoding=3, text=["2001"]))
        if path == paths["first"]:
            tag.add(TPE1(encoding=3, text=["Credited Ensemble"]))
        tag.save(path)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3))
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(root)
        service.scan(roots=[root])
        service.update_settings(
            {"tag_editor_enabled": True, "backup_directory": str(tmp_path / "recovery")}
        )
        yield service, paths
    finally:
        service.close()


def _request(
    service: AutomationService,
    *paths: Path,
    file_pattern: str = "{artist} - {title}",
    folder_pattern: str | None = None,
) -> dict[str, Any]:
    request = {
        "tracks": [
            {"inventory_id": service.get_inventory(path)["id"], "path": str(path)} for path in paths
        ],
        "file_pattern": file_pattern,
    }
    if folder_pattern is not None:
        request["folder_pattern"] = folder_pattern
    return request


def _changes(item: dict[str, Any]) -> dict[str, tuple[list[str], list[str]]]:
    return {change["field"]: (change["before"], change["after"]) for change in item["changes"]}


@pytest.mark.parametrize(
    ("file_pattern", "name", "expected"),
    [
        ("{artist} - {title}", "River Band \N{FULLWIDTH HYPHEN-MINUS} Night Drive.mp3", None),
        (
            "{artist} \N{FULLWIDTH HYPHEN-MINUS} {title}",
            "River Band \N{FULLWIDTH HYPHEN-MINUS} Night Drive.mp3",
            {"artist": "River Band", "title": "Night Drive"},
        ),
        ("{title}", "Cafe\u0301.mp3", {"title": "Cafe\u0301"}),
        (
            "{tracknumber}. {title}",
            "003. Night Drive.mp3",
            {"track_number": "3", "title": "Night Drive"},
        ),
        ("{tracknumber}. {title}", "00. Night Drive.mp3", None),
        (
            "{tracknumber}. {title}",
            "\N{FULLWIDTH DIGIT ZERO}\N{FULLWIDTH DIGIT THREE}. Night Drive.mp3",
            None,
        ),
        ("{tracknumber}. {title}", "1-03. Night Drive.mp3", None),
        (
            "{discnumber}-{tracknumber} {title}",
            "1-03 Night Drive.mp3",
            {"disc_number": "1", "track_number": "3", "title": "Night Drive"},
        ),
        ("{title}", ".mp3", None),
        ("{title}", "Song.MP3.mp3", {"title": "Song.MP3"}),
        ("{album} ({date})", "Best Of (1999).mp3", {"album": "Best Of", "date": "1999"}),
        ("{album} ({date})", "Best Of (Remastered).mp3", None),
        ("{album} ({date})", "Best Of (Remaster) (1999).mp3", None),
        ("{bpm}", "1000.mp3", None),
        ("{mood}", "Loud.mp3", None),
        ("{initial_key}", "H.mp3", None),
        ("{movement_number}", "10000.mp3", None),
    ],
)
def test_literal_patterns_and_typed_values(file_pattern, name, expected) -> None:
    root = PureWindowsPath(r"\\test-server\Music")
    pattern = TagNamePattern.compile(file_pattern)
    if expected is None:
        with pytest.raises(TagNameNoMatch):
            pattern.match(root / name, root)
    else:
        assert pattern.match(root / name, root).values == expected


def test_whitespace_only_value_counts_as_empty() -> None:
    root = Path("Library")
    match = TagNamePattern.compile("{title}").match(root / "Night Drive.mp3", root)
    assert [action.value for action in match.actions({"title": (" ", "  ")}, overwrite=False)] == [
        "Night Drive"
    ]


def test_invalid_typed_names_are_left_out_of_draft_and_exact_previews(library) -> None:
    service, paths = library
    good, invalid = paths["year"], paths["bad_year"]
    request = _request(
        service, good, invalid, file_pattern="{title}", folder_pattern="{album} ({date})"
    )
    for draft in (True, False):
        result = service.invoke(_PREVIEW, {**request, "match_only": draft})
        assert [item["path"] for item in result["items"]] == [str(good)]
        assert [item["path"] for item in result["unmatched"]] == [str(invalid)]
        assert "date" in result["unmatched"][0]["reason"].lower()
        assert bool(result.get("confirmation_id")) is not draft


def test_a_field_policy_refusal_leaves_the_other_name_match_confirmable(library) -> None:
    service, paths = library
    refused, good = paths["first"], paths["second"]
    service.update_settings(
        {"tag_names_allow_overwrite": True, "field_policy_artist": "fill_if_empty"}
    )
    before = refused.read_bytes()
    result = service.invoke(_PREVIEW, _request(service, refused, good))
    assert result["status"] == "ready"
    assert [item["path"] for item in result["items"]] == [str(good)]
    assert [item["path"] for item in result["refusals"]] == [str(refused)]
    service.invoke(_APPLY, {"confirmation_id": result["confirmation_id"]})
    assert ID3(good)["TIT2"].text == ["Night Drive"]
    assert refused.read_bytes() == before


def test_preview_skips_unmatched_and_ambiguous_names_and_undo_restores_one_batch(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    selected = [paths[key] for key in ("first", "unmatched", "second", "ambiguous")]
    before = [path.read_bytes() for path in selected]

    preview = service.invoke(_PREVIEW, _request(service, *selected))

    assert preview["status"] == "ready"
    assert preview["selection_count"] == 4
    assert preview["write_count"] == 2
    assert [item["path"] for item in preview["items"]] == [str(selected[0]), str(selected[2])]
    assert _changes(preview["items"][0]) == {"title": ([], ["Early Light"])}
    assert _changes(preview["items"][1]) == {
        "artist": ([], ["River Band"]),
        "title": ([], ["Night Drive"]),
    }
    assert [row["path"] for row in preview["unmatched"]] == [str(selected[1]), str(selected[3])]
    assert all(row["reason"] for row in preview["unmatched"])
    assert [path.read_bytes() for path in selected] == before

    confirmation = {"confirmation_id": preview["confirmation_id"]}
    result = service.invoke(_APPLY, confirmation)

    assert result["written"] == 2
    assert [ID3(selected[index])["TIT2"].text for index in (0, 2)] == [
        ["Early Light"],
        ["Night Drive"],
    ]
    assert ID3(selected[0])["TPE1"].text == ["Credited Ensemble"]
    assert ID3(selected[0])["TDRC"].text[0].year == 2001
    assert [selected[index].read_bytes() for index in (1, 3)] == [before[1], before[3]]
    assert [Path(path).read_bytes() for path in result["backup_paths"]] == [before[0], before[2]]
    with pytest.raises(ValueError, match=r"already confirmed|new tag preview"):
        service.invoke(_APPLY, confirmation)
    assert result["undo_operation"] == "review.bulk_undo"
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert [path.read_bytes() for path in selected] == before


def test_folder_pattern_takes_nearest_parents_and_stops_at_the_library_root(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["numbered"]
    shallow = paths["shallow"]
    before = path.read_bytes()
    shallow_before = shallow.read_bytes()

    preview = service.invoke(
        _PREVIEW,
        _request(
            service,
            path,
            shallow,
            file_pattern="{tracknumber}. {title}",
            folder_pattern="{albumartist}/{album}",
        ),
    )

    assert preview["status"] == "ready"
    assert preview["write_count"] == 1
    item = preview["items"][0]
    assert _changes(item) == {
        "track_number": ([], ["7"]),
        "title": ([], ["Morning Blue"]),
        "album_artist": ([], ["Example Artist"]),
        "album": ([], ["Example Album"]),
    }
    assert item["sources"]["album_artist"] == {
        "kind": "folder",
        "name": "Example Artist",
        "levels_up": 2,
    }
    assert item["sources"]["album"] == {"kind": "folder", "name": "Example Album", "levels_up": 1}
    assert [row["path"] for row in preview["unmatched"]] == [str(shallow)]
    assert "folder" in preview["unmatched"][0]["reason"].lower()
    assert path.read_bytes() == before
    service.invoke(_APPLY, {"confirmation_id": preview["confirmation_id"]})
    tags = ID3(path)
    assert tags["TRCK"].text == ["7"]
    assert tags["TPE2"].text == ["Example Artist"]
    assert shallow.read_bytes() == shallow_before


def test_live_matches_read_indexed_paths_without_media_or_confirmation(
    library: tuple[AutomationService, dict[str, Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = library
    path = paths["numbered"]

    def forbid_media(*_args: object) -> Any:
        pytest.fail("Draft matching must use only the index")

    monkeypatch.setattr(tag_editor, "capture_source_identity", forbid_media)
    monkeypatch.setattr(tag_editor, "read_editable_tags", forbid_media)
    request = _request(
        service, path, file_pattern="{tracknumber}. {title}", folder_pattern="{albumartist}/{album}"
    )
    result = service.invoke(_PREVIEW, {**request, "match_only": True})

    assert result["status"] == "matched"
    assert result["write_count"] == 0 and "confirmation_id" not in result
    assert result["items"][0]["values"]["track_number"] == "7"
    assert result["items"][0]["sources"]["album"]["name"] == "Example Album"


def test_folder_literals_never_search_higher_for_a_matching_component(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["numbered"]
    request = _request(
        service, path, file_pattern="{tracknumber}. {title}", folder_pattern="Archive/{album}"
    )

    result = service.invoke(_PREVIEW, request)

    assert result["write_count"] == 0 and "confirmation_id" not in result
    assert result["unmatched"][0]["path"] == str(path)
    assert "Example Artist" in result["unmatched"][0]["reason"]


@pytest.mark.parametrize("large", [False, True])
def test_folder_preview_binds_the_saved_scan_root_even_with_a_different_write_boundary(
    library: tuple[AutomationService, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
    large: bool,
) -> None:
    service, paths = library
    path = paths["numbered"]
    before = path.read_bytes()
    # A configured local Plex mapping can be narrower than a saved Library scan root.
    # Model that boundary locally without configuring or calling a server.
    monkeypatch.setattr(tag_editor, "containing_mutation_root", lambda *_args: path.parent)
    request = _request(
        service, path, file_pattern="{tracknumber}. {title}", folder_pattern="{albumartist}/{album}"
    )
    if large:
        run = service.invoke("library.tags.batch.preview", request)
        assert run["status"] == "completed", run
        preview = run["result"]
    else:
        preview = service.invoke(_PREVIEW, request)
    assert preview["status"] == "ready"
    assert preview["items"][0]["sources"]["album_artist"]["name"] == "Example Artist"

    service.add_root(path.parents[1])
    confirmation = {"confirmation_id": preview["confirmation_id"]}
    if large:
        run = service.invoke("library.tags.batch.apply", confirmation)
        assert run["status"] == "completed", run
        assert run["result"]["written"] == 0
        assert "Library root changed" in run["result"]["left_out"][0]["reason"]
    else:
        with pytest.raises(ValueError, match="Library root changed"):
            service.invoke(_APPLY, confirmation)
    assert path.read_bytes() == before


def test_overwrite_opt_in_still_obeys_the_field_write_policy(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["first"]
    before = path.read_bytes()
    request = _request(service, path)
    initial = service.invoke(_PREVIEW, request)
    assert "artist" not in _changes(initial["items"][0])

    service.update_settings({"tag_names_allow_overwrite": True})
    enabled = service.invoke(_PREVIEW, request)
    assert _changes(enabled["items"][0])["artist"] == (["Credited Ensemble"], ["River Band"])

    service.update_settings({"field_policy_artist": "never_change"})
    blocked = service.invoke(_PREVIEW, request)
    assert "confirmation_id" not in blocked
    assert "field policy" in blocked["refusals"][0]["reason"]
    assert path.read_bytes() == before


def test_overwrite_confirmation_cannot_be_used_after_overwrite_is_turned_off(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["first"]
    before = path.read_bytes()
    service.update_settings({"tag_names_allow_overwrite": True})
    preview = service.invoke(_PREVIEW, _request(service, path))
    assert _changes(preview["items"][0])["artist"] == (["Credited Ensemble"], ["River Band"])

    service.update_settings({"tag_names_allow_overwrite": False})

    with pytest.raises(ValueError, match=r"overwrite|new tag preview"):
        service.invoke(_APPLY, {"confirmation_id": preview["confirmation_id"]})
    assert path.read_bytes() == before


def test_apply_refuses_replaced_bytes_even_when_size_and_mtime_are_unchanged(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    first, second = (paths[key] for key in ("first", "second"))
    preview = service.invoke(_PREVIEW, _request(service, first, second))
    first_before = first.read_bytes()
    second_before = second.read_bytes()
    stat = second.stat()
    replacement = second_before[:-1] + bytes([second_before[-1] ^ 1])
    second.write_bytes(replacement)
    os.utime(second, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    with pytest.raises(ValueError, match=r"changed|new tag preview"):
        service.invoke(_APPLY, {"confirmation_id": preview["confirmation_id"]})

    assert first.read_bytes() == first_before
    assert second.read_bytes() == replacement


def test_names_preview_obeys_the_editor_batch_limit(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    selected = [paths["first"], paths["unmatched"]]
    service.update_settings({"tag_editor_batch_size": 1})

    with pytest.raises(ValueError, match=r"selection|limit"):
        service.invoke(_PREVIEW, _request(service, *selected))


def test_names_preview_refuses_a_caller_path_that_differs_from_inventory(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    first, second = (paths[key] for key in ("first", "second"))
    before = (first.read_bytes(), second.read_bytes())
    request = _request(service, first)
    request["tracks"][0]["path"] = str(second)

    preview = service.invoke(_PREVIEW, request)

    assert "confirmation_id" not in preview
    assert "exact" in preview["refusals"][0]["reason"].lower()
    assert (first.read_bytes(), second.read_bytes()) == before


def test_only_unmatched_rows_produce_no_confirmation(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["unmatched"]
    before = path.read_bytes()

    preview = service.invoke(_PREVIEW, _request(service, path))

    assert preview["write_count"] == 0
    assert "confirmation_id" not in preview
    assert [row["path"] for row in preview["unmatched"]] == [str(path)]
    assert path.read_bytes() == before


def test_large_names_preview_pages_sources_and_undoes_the_whole_edit(
    library: tuple[AutomationService, dict[str, Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tag_editor_batches, "CHUNK_TRACKS", 1)
    service, paths = library
    selected = [paths[key] for key in ("first", "unmatched", "second")]
    before = [path.read_bytes() for path in selected]
    request = _request(service, *selected)

    preview_run = service.invoke("library.tags.batch.preview", request)
    assert preview_run["status"] == "completed", preview_run
    preview = preview_run["result"]
    assert (preview["write_count"], preview["left_out_count"], preview["chunk_count"]) == (2, 1, 3)
    confirmation = {"confirmation_id": preview["confirmation_id"]}
    matches = service.invoke("library.tags.batch.items", {**confirmation, "offset": 1})
    assert matches["items"][0]["sources"]["title"]["name"] == selected[2].name
    left_out = service.invoke("library.tags.batch.items", {**confirmation, "kind": "left_out"})
    assert [item["path"] for item in left_out["items"]] == [str(selected[1])]
    assert [path.read_bytes() for path in selected] == before

    apply_run = service.invoke("library.tags.batch.apply", confirmation)
    assert apply_run["status"] == "completed", apply_run
    result = apply_run["result"]
    assert result["written"] == 2
    assert ID3(selected[0])["TIT2"].text == ["Early Light"]
    assert ID3(selected[2])["TIT2"].text == ["Night Drive"]
    assert selected[1].read_bytes() == before[1]
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert [path.read_bytes() for path in selected] == before


def test_large_names_preview_without_writes_pages_exclusions_and_cannot_apply(
    library: tuple[AutomationService, dict[str, Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tag_editor_batches, "SAMPLE_SIZE", 1)
    service, paths = library
    selected = [paths[key] for key in ("unmatched", "ambiguous")]
    before = [path.read_bytes() for path in selected]
    run = service.invoke("library.tags.batch.preview", _request(service, *selected))
    assert run["status"] == "completed", run
    preview = run["result"]
    assert preview["write_count"] == 0
    assert "confirmation_id" not in preview
    paging = {"confirmation_id": preview["preview_id"]}
    page = service.invoke("library.tags.batch.items", {**paging, "kind": "left_out", "offset": 1})
    assert page["total"] == 2
    assert [item["path"] for item in page["items"]] == [str(selected[1])]
    with pytest.raises(ValueError, match="no changes"):
        service.invoke("library.tags.batch.apply", paging)
    assert [path.read_bytes() for path in selected] == before


def test_large_pattern_preview_holds_writes_if_overwrite_is_disabled(
    library: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, paths = library
    path = paths["first"]
    before = path.read_bytes()
    service.update_settings({"tag_names_allow_overwrite": True})
    run = service.invoke("library.tags.batch.preview", _request(service, path))
    assert run["status"] == "completed", run
    assert _changes(run["result"]["items"][0])["artist"] == (["Credited Ensemble"], ["River Band"])
    service.update_settings({"tag_names_allow_overwrite": False})
    with pytest.raises(ValueError, match=r"overwrite|Preview the tag edit again"):
        service.invoke(
            "library.tags.batch.apply", {"confirmation_id": run["result"]["confirmation_id"]}
        )
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "pattern",
    [
        "{title.__class__}",
        "{title[0]}",
        "{title!r}",
        "{title:>20}",
        "{musicbrainz_album_id}",
        "{artist}{title}",
        "{title}/{artist}",
    ],
)
def test_pattern_accepts_only_closed_fields_and_literals(
    library: tuple[AutomationService, dict[str, Path]],
    pattern: str,
) -> None:
    service, paths = library
    path = paths["first"]
    before = path.read_bytes()

    with pytest.raises(ValueError, match=r"(?i)pattern|field from the list|between two fields"):
        service.invoke(_PREVIEW, _request(service, path, file_pattern=pattern))

    assert path.read_bytes() == before


@pytest.mark.allow_loopback
@pytest.mark.parametrize("transport", ["http", "mcp", "cli"])
def test_transports_preview_the_same_exact_values(
    library: tuple[AutomationService, dict[str, Path]],
    transport: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    service, paths = library
    path = paths["first"]
    before = path.read_bytes()
    request = _request(service, path)
    if transport == "http":
        token = "synthetic-tag-names"
        with TestClient(create_api_app(service, api_token=token)) as client:
            response = client.post(
                "/v1/library/tags/names/preview",
                json=request,
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200, response.json()
        document = response.json()
    elif transport == "mcp":

        async def preview_with_mcp() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as client:
                reply = await client.call_tool("library_tags_names_preview", request)
                assert not reply.is_error
                return json.loads(getattr(reply.content[0], "text", ""))

        document = asyncio.run(preview_with_mcp())
    else:
        request_file = tmp_path / "pattern-request.json"
        request_file.write_text(json.dumps(request), encoding="utf-8")
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: service.paths))
        capsys.readouterr()
        assert main(["automation", "call", _PREVIEW, "--input-file", str(request_file)]) == 0
        document = json.loads(capsys.readouterr().out)

    assert document["status"] == "ready"
    assert _changes(document["items"][0]) == {"title": ([], ["Early Light"])}
    assert path.read_bytes() == before
