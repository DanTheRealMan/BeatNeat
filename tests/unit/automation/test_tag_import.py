"""CSV import previews and writes the exact rows through the normal metadata transaction."""

from __future__ import annotations

import asyncio
import csv
import json
import os
from base64 import b64decode, b64encode
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1

from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW
from beatneat.cli import main
from beatneat.config import AppPaths


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, tuple[Path, Path]]]:
    app = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    media = tmp_path / "Music"
    media.mkdir()
    paths = media / "One.mp3", media / "Two.mp3"
    for path in paths:
        tag = ID3()
        tag.add(TIT2(encoding=3, text=["Before"]))
        tag.add(TPE1(encoding=3, text=["Example Artist"]))
        tag.add(TALB(encoding=3, text=["Example Album"]))
        tag.add(TDRC(encoding=3, text=["1984"]))
        tag.save(path)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3))
    app.add_root(media)
    app.scan(roots=[media])
    app.update_settings({"backup_directory": str(tmp_path / "recovery")})
    try:
        yield app, paths
    finally:
        app.close()


def _request(
    *rows: tuple[str, str],
    field: str = "title",
    identity: str = "path",
) -> dict[str, Any]:
    data = StringIO(newline="")
    csv.writer(data).writerows((("File", "New tag"), *rows))
    return {
        "csv_base64": b64encode(data.getvalue().encode("utf-8-sig")).decode("ascii"),
        "encoding": "utf-8-sig",
        "identity_column": "File",
        "identity_kind": identity,
        "field_columns": {"New tag": field},
    }


def test_preview_lists_unmatched_rows_and_undo_restores_one_exact_batch(
    library: tuple[AutomationService, tuple[Path, Path]],
) -> None:
    app, paths = library
    before = tuple(path.read_bytes() for path in paths)
    preview = app.invoke(
        TAG_IMPORT_PREVIEW,
        _request(
            (str(paths[0]), "Example title"), ("Unknown.mp3", "Skip"), (str(paths[1]), "Second")
        ),
    )

    assert preview["status"] == "ready"
    assert preview["csv_row_count"] == 3
    assert preview["write_count"] == 2
    assert [item["line"] for item in preview["items"]] == [2, 4]
    assert preview["items"][0]["changes"] == [
        {"field": "title", "before": ["Before"], "after": ["Example title"]}
    ]
    assert [row["line"] for row in preview["csv_refusals"]] == [3]
    assert tuple(path.read_bytes() for path in paths) == before
    result = app.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})

    assert [ID3(path)["TIT2"].text for path in paths] == [["Example title"], ["Second"]]
    assert result["written"] == 2
    assert result["undo_operation"] == "review.bulk_undo"
    assert tuple(Path(path).read_bytes() for path in result["backup_paths"]) == before
    with pytest.raises(ValueError, match=r"already confirmed|new tag preview"):
        app.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    app.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert tuple(path.read_bytes() for path in paths) == before


def test_import_reports_a_container_it_cannot_read_and_previews_the_next_row(library) -> None:
    app, (good, _) = library
    bad = write_flac(good.with_name("Synthetic.flac"))
    app.scan(selected_files=[bad])
    original = bad.stat()
    bad.write_bytes(bytes(original.st_size))
    os.utime(bad, ns=(original.st_atime_ns, original.st_mtime_ns))

    preview = app.invoke(
        TAG_IMPORT_PREVIEW,
        _request((str(bad), "Unreadable"), (str(good), "New title")),
    )

    assert preview["status"] == "ready"
    assert [item["path"] for item in preview["items"]] == [str(good)]
    (refusal,) = preview["refusals"]
    assert refusal["line"] == 2
    assert "tags could not be read" in refusal["reason"]


def test_a_changed_source_refuses_apply_before_even_the_unchanged_track_is_written(
    library: tuple[AutomationService, tuple[Path, Path]],
) -> None:
    app, paths = library
    preview = app.invoke(TAG_IMPORT_PREVIEW, _request(*((str(path), "Update") for path in paths)))
    changed = paths[1]
    before = changed.read_bytes()
    identity = changed.stat()
    replaced = before.replace(b"Before", b"Other!", 1)
    assert replaced != before and len(replaced) == len(before)
    changed.write_bytes(replaced)
    os.utime(changed, ns=(identity.st_atime_ns, identity.st_mtime_ns))

    with pytest.raises(ValueError, match=r"changed|new tag preview"):
        app.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})

    assert ID3(paths[0])["TIT2"].text == ["Before"]
    assert changed.read_bytes() == replaced


@pytest.mark.allow_loopback
def test_blank_cell_setting_and_refused_field_policy_through_http(
    library: tuple[AutomationService, tuple[Path, Path]],
) -> None:
    app, paths = library
    token = "synthetic-tag-import"
    test_api = create_api_app(app, api_token=token)
    headers = {"Authorization": f"Bearer {token}"}
    route = "/v1/library/tags/import/preview"
    request = _request((str(paths[0]), ""), field="date")
    before = paths[0].read_bytes()
    with TestClient(test_api) as client:
        response = client.post(route, json=request, headers=headers)
        assert response.status_code == 200, response.json()
        assert response.json()["status"] == "no_changes"
        assert response.json()["csv_unchanged_lines"] == [2]
        assert "confirmation_id" not in response.json()

        app.update_settings(
            {"tag_import_blank_cells": "clear", "field_policy_date": "never_change"}
        )
        response = client.post(route, json=request, headers=headers)
        assert response.status_code == 200, response.json()
        assert response.json()["status"] == "refused"
        assert response.json()["refusals"][0]["line"] == 2
        assert "confirmation_id" not in response.json()

        app.update_settings({"field_policy_date": "propose"})
        response = client.post(route, json=request, headers=headers)
        assert response.status_code == 200, response.json()
        preview = response.json()
        assert preview["items"][0]["changes"] == [
            {"field": "date", "before": ["1984"], "after": []}
        ]
        assert paths[0].read_bytes() == before
        confirmation = {"confirmation_id": preview["confirmation_id"]}
        response = client.post("/v1/library/tags/apply", json=confirmation, headers=headers)
        assert response.status_code == 200, response.json()
        assert "TDRC" not in ID3(paths[0])


def test_csv_uploads_are_refused_as_durable_operation_runs(
    library: tuple[AutomationService, tuple[Path, Path]],
) -> None:
    app, paths = library
    with pytest.raises(ValueError, match="Call it directly"):
        app.invoke(
            "operations.runs.submit",
            {"operation": TAG_IMPORT_PREVIEW, "arguments": _request((str(paths[0]), "Upload"))},
        )
    assert app.list_operation_runs(operation=TAG_IMPORT_PREVIEW)["runs"] == []


def test_csv_command_requires_a_new_preview_for_unread_moves(
    library: tuple[AutomationService, tuple[Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app, paths = library
    track = paths[0]
    original = track.read_bytes()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: app.paths))
    monkeypatch.setattr(
        AutomationService, "unread_navidrome_moves", lambda _self, selected: frozenset(selected)
    )
    request = _request((str(track), "Edited title"))
    preview = app.invoke(TAG_IMPORT_PREVIEW, request)
    assert preview["navidrome_unread_moves"] == [str(track)]
    assert preview["navidrome_write_now"] is False
    capsys.readouterr()
    for choice, code in (("true", 2), (True, 0)):
        body = json.dumps({**request, "navidrome_write_now": choice})
        assert main(["automation", "call", TAG_IMPORT_PREVIEW, "--input", body]) == code
        output = capsys.readouterr()
        if code:
            assert "navidrome_write_now" in output.err
            continue
        fresh = json.loads(output.out)
        assert fresh["navidrome_write_now"] is True
        assert fresh["navidrome_unread_moves"] == [str(track)]
        assert "loses the plays" in fresh["navidrome_wait_note"]
        assert fresh["confirmation_id"] != preview["confirmation_id"]
    assert track.read_bytes() == original


@pytest.mark.allow_loopback
def test_cli_csv_file_and_mcp_select_the_same_exact_track_id(
    library: tuple[AutomationService, tuple[Path, Path]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app, paths = library
    track_id = app.get_inventory(paths[1])["id"]
    request = _request((str(track_id), "An edited title"), identity="id")
    data_file = tmp_path / "edits.csv"
    mapping_file = tmp_path / "mapping.json"
    data_file.write_bytes(b64decode(request["csv_base64"]))
    mapping_file.write_text(
        json.dumps({key: value for key, value in request.items() if key != "csv_base64"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: app.paths))
    capsys.readouterr()
    assert (
        main(
            [
                "automation",
                "call",
                TAG_IMPORT_PREVIEW,
                "--csv-file",
                str(data_file),
                "--input-file",
                str(mapping_file),
            ]
        )
        == 0
    )
    from_cli = json.loads(capsys.readouterr().out)

    async def preview_with_mcp() -> dict[str, Any]:
        async with Client(create_mcp_server(app)) as client:
            reply = await client.call_tool("library_tags_import_preview", request)
            assert not reply.is_error
            return json.loads(getattr(reply.content[0], "text", ""))

    from_mcp = asyncio.run(preview_with_mcp())
    assert from_cli["status"] == from_mcp["status"] == "ready"
    assert from_cli["items"][0]["inventory_id"] == from_mcp["items"][0]["inventory_id"] == track_id
    assert from_cli["items"][0]["changes"] == from_mcp["items"][0]["changes"]
    assert ID3(paths[1])["TIT2"].text == ["Before"]
