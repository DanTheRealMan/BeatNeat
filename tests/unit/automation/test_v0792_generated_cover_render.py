"""0.7.92 (review finding 6): ``artwork.generated.render`` on every interface.

A generated text cover's address is its specification (``mp3gen:text-cover/v1/<base64url
JSON>``); only the writer's ``generated`` image client draws it, so reviewers' tools could not
look at one. The read-only operation draws it with that client (the same renderer and size, the
bytes a pin's SHA-256 names) and returns the PNG, optionally saved to a path the caller names.
HTTP (TestClient), MCP (in-process client), the generic call and the terminal; the UAT sandbox
only, nothing drawn needs the network.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from PIL import Image

from beatneat.application.provider_runtime import representative_image_clients
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    _CAPABILITIES,
    AutomationService,
    _artwork_perceptual_hash,
    _embedded_artwork,
)
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.providers.generated_cover import (
    GeneratedCoverSpec,
    render_generated_cover,
)

pytestmark = pytest.mark.allow_loopback

TOKEN = "generated-cover-render-0792-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_SPEC = GeneratedCoverSpec.of(album="Hell Bent for Leather", artist="Frankie Laine", date="1961")
_URL = _SPEC.url()
_PNG = render_generated_cover(_SPEC)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-render")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _png(result: dict[str, Any]) -> bytes:
    return base64.b64decode(result["png_base64"])


def test_it_draws_exactly_what_the_writer_fetches(service: AutomationService) -> None:
    result = service.invoke("artwork.generated.render", {"url": _URL})

    writer = representative_image_clients()["generated"].fetch(_URL, maximum_bytes=25_000_000)
    data = _png(result)
    assert data == writer.data == _PNG
    assert result["url"] == _URL
    assert result["spec"] == {
        "album": "Hell Bent for Leather",
        "artist": "Frankie Laine",
        "year": "1961",
    }
    assert (result["width"], result["height"], result["drawn_size"]) == (1000, 1000, 1000)
    assert result["content_type"] == "image/png"
    assert result["byte_count"] == len(data)
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["perceptual_hash"] == _artwork_perceptual_hash(data)
    assert (result["provider_key"], result["image_id"]) == ("generated", _SPEC.image_id())
    assert result["representative_kind"] == "generated_text_cover"
    assert result["media_changed"] is False
    with Image.open(BytesIO(data)) as image:
        assert image.format == "PNG" and image.size == (1000, 1000)
    # What an MP3 carries of it under the current artwork_max_dimension.
    maximum = service.get_settings()["artwork_max_dimension"]
    embedded = _embedded_artwork(data, "image/png", maximum, source_path=Path("cover.mp3"))
    assert result["embedded"]["sha256"] == hashlib.sha256(embedded.data).hexdigest()
    assert result["embedded"]["same_bytes"] is (embedded.data == data)
    assert result["embedded"]["maximum_dimension"] == maximum
    # The pin target a reviewer passes to artwork_choices or artwork.cover_only.
    assert result["pin_target"] == {
        "provider_key": "generated",
        "image_id": _SPEC.image_id(),
        "image_url": _URL,
        "sha256": result["sha256"],
        "perceptual_hash": result["perceptual_hash"],
        "representative_kind": "generated_text_cover",
    }


def test_a_spec_names_the_same_cover_and_the_data_can_be_left_out(
    service: AutomationService,
) -> None:
    by_spec = service.invoke(
        "artwork.generated.render",
        {
            "spec": {"album": "Hell Bent for Leather", "artist": "Frankie Laine", "year": "1961"},
            "include_data": False,
        },
    )
    assert by_spec["url"] == _URL
    assert by_spec["sha256"] == hashlib.sha256(_PNG).hexdigest()
    assert "png_base64" not in by_spec
    album_only = service.invoke("artwork.generated.render", {"spec": {"album": "Rawhide"}})
    assert album_only["spec"] == {"album": "Rawhide", "artist": ""}


def test_it_saves_the_png_where_the_caller_names(
    service: AutomationService, tmp_path: Path
) -> None:
    target = tmp_path / "covers" / "generated.png"
    target.parent.mkdir()

    saved = service.invoke("artwork.generated.render", {"url": _URL, "output_path": str(target)})
    assert saved["output_path"] == str(target)
    assert target.read_bytes() == _PNG
    assert [path.name for path in target.parent.iterdir()] == ["generated.png"]
    with pytest.raises(ValueError, match="already exists"):
        service.invoke("artwork.generated.render", {"url": _URL, "output_path": str(target)})
    target.write_bytes(b"old")
    service.invoke(
        "artwork.generated.render",
        {"url": _URL, "output_path": str(target), "replace_existing": True},
    )
    assert target.read_bytes() == _PNG
    for bad, message in (
        ("generated.png", "absolute"),
        (str(tmp_path / "generated.jpg"), r"\.png"),
        (str(tmp_path / "missing" / "generated.png"), "does not exist"),
    ):
        with pytest.raises(ValueError, match=message):
            service.invoke("artwork.generated.render", {"url": _URL, "output_path": bad})


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"url": "https://coverartarchive.org/release/x/1.jpg"}, "generated text cover"),
        ({"url": "mp3gen:text-cover/v1/!!!"}, "not a valid generated"),
        ({"url": _URL[:-2]}, "not a valid generated"),
        ({"url": _URL, "spec": {"album": "Rawhide"}}, "not both"),
        ({}, "not both"),
        ({"spec": {"album": "Rawhide", "label": "Columbia"}}, "spec.label.*album, artist, year"),
        ({"spec": {"album": "Rawhide", "year": "61"}}, "four digits"),
        ({"url": _URL, "include_data": "no"}, "true or false"),
    ],
    ids=[
        "https_url",
        "malformed",
        "not_canonical",
        "both",
        "neither",
        "unknown_field",
        "bad_year",
        "include_data",
    ],
)
def test_invalid_requests_are_refused(
    service: AutomationService, arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        service.invoke("artwork.generated.render", arguments)


def test_the_catalog_names_it_read_only_on_every_interface(service: AutomationService) -> None:
    capability = next(item for item in _CAPABILITIES if item.name == "artwork.generated.render")
    assert capability.group == "artwork"
    assert not (capability.mutates_media or capability.mutates_database or capability.uses_network)
    assert capability.confirmation == "none"
    listed = {item["name"] for item in service.invoke("system.capabilities", {})["operations"]}
    assert "artwork.generated.render" in listed
    assert interface_map.http_routes_by_operation()["artwork.generated.render"] == [
        "POST /v1/artwork/generated/render"
    ]
    assert interface_map.mcp_tools_by_operation()["artwork.generated.render"] == [
        "artwork_generated_render"
    ]


def test_http_draws_it_and_refuses_an_https_url(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        drawn = client.post("/v1/artwork/generated/render", json={"url": _URL}, headers=HEADERS)
        assert drawn.status_code == 200, drawn.text
        assert _png(drawn.json()) == _PNG
        by_spec = client.post(
            "/v1/artwork/generated/render",
            json={
                "spec": {
                    "album": "Hell Bent for Leather",
                    "artist": "Frankie Laine",
                    "year": "1961",
                },
                "include_data": False,
            },
            headers=HEADERS,
        )
        assert by_spec.status_code == 200 and by_spec.json()["url"] == _URL
        refused = client.post(
            "/v1/artwork/generated/render",
            json={"url": "https://cdn-images.dzcdn.net/images/cover/x/1000x1000.jpg"},
            headers=HEADERS,
        )
        assert refused.status_code == 400
        assert "generated text cover" in refused.text
        both = client.post(
            "/v1/artwork/generated/render",
            json={"url": _URL, "spec": {"album": "Rawhide"}},
            headers=HEADERS,
        )
        assert both.status_code == 400
        unknown = client.post(
            "/v1/artwork/generated/render", json={"url": _URL, "size": 500}, headers=HEADERS
        )
        assert unknown.status_code == 422
        unauthenticated = client.post("/v1/artwork/generated/render", json={"url": _URL})
        assert unauthenticated.status_code == 401


def test_mcp_draws_it_and_refuses_a_malformed_address(service: AutomationService) -> None:
    server = create_mcp_server(service)
    drawn = _mcp(server, "artwork_generated_render", {"url": _URL, "include_data": False})
    assert not drawn.is_error, drawn
    text = "".join(getattr(item, "text", "") for item in drawn.content)
    assert json.loads(text)["sha256"] == hashlib.sha256(_PNG).hexdigest()
    refused = _mcp(server, "artwork_generated_render", {"url": "mp3gen:text-cover/v1/!!!"})
    assert refused.is_error


def test_the_terminal_draws_and_saves_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    target = tmp_path / "cover.png"
    request = tmp_path / "render.json"
    request.write_text(
        json.dumps({"url": _URL, "output_path": str(target), "include_data": False}),
        encoding="utf-8",
    )

    assert (
        main(["automation", "call", "artwork.generated.render", "--input-file", str(request)]) == 0
    )
    printed = json.loads(capsys.readouterr().out)
    assert printed["output_path"] == str(target)
    assert printed["sha256"] == hashlib.sha256(_PNG).hexdigest()
    assert target.read_bytes() == _PNG
