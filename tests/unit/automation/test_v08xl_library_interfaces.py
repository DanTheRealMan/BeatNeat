"""0.8.10: the Library's Format filter and new pipeline views, and the byte check of named
files, through every interface (the service, the generic invoke the terminal uses, HTTP and MCP).

``library.inventory.list`` takes ``formats`` (the Library's Format filter) and the pipeline values
``fingerprinted`` and ``identified`` (the Library header's counts); ``duplicates.verify`` takes
``paths`` (the Duplicates workspace's "Check the bytes match"). Synthetic files only.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _mp3

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()


def _paths(result: dict[str, Any]) -> list[str]:
    return sorted(Path(str(item["path"])).name for item in result["items"])


@pytest.mark.allow_loopback
def test_formats_and_the_new_pipeline_views_through_every_interface(
    library: tuple[AutomationService, Path],
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, music = library
    first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
    second = _mp3(music / "B" / "Roam.mp3", title="Roam", marker=b"ROAM")
    service.scan(roots=[music])
    _fingerprint(service, [first], "d" * 64)

    direct = service.list_inventory(formats=["MP3"])
    generic = service.invoke("library.inventory.list", {"formats": ["mp3"]})
    fingerprinted = service.list_inventory(pipeline="fingerprinted")
    identified = service.list_inventory(pipeline="identified")
    none = service.list_inventory(formats=["flac"])
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        http = client.get(
            "/v1/library/inventory", params={"formats": ["flac"]}, headers=headers
        ).json()
        bad = client.get("/v1/library/inventory", params={"formats": ["../x"]}, headers=headers)
    server = create_mcp_server(service)

    async def call() -> Any:
        return await server.call_tool(
            "library_list_inventory", {"pipeline": "fingerprinted", "formats": ["mp3"]}
        )

    mcp = anyio.run(call)

    assert _paths(direct) == ["Love Shack.mp3", "Roam.mp3"] == _paths(generic)
    assert direct["formats"] == ["mp3"]
    assert _paths(fingerprinted) == ["Love Shack.mp3"]
    assert identified["total"] == 0
    assert none["total"] == 0 and http["total"] == 0
    assert bad.status_code in {400, 422}
    assert "Love Shack.mp3" in json.dumps(mcp.structured_content or {}, default=str)
    assert "Roam.mp3" not in json.dumps(mcp.structured_content or {}, default=str)
    assert all(item["applied"] is False for item in direct["items"])
    assert second.is_file()


@pytest.mark.allow_loopback
def test_the_byte_check_of_named_files_through_every_interface(
    library: tuple[AutomationService, Path],
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, music = library
    kept = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
    copy = music / "B" / "Love Shack.mp3"
    copy.parent.mkdir()
    shutil.copy2(kept, copy)
    other = _mp3(music / "C" / "Love Shack.mp3", title="Love Shack", marker=b"DIFF")
    service.scan(roots=[music])
    paths = [kept, copy, other]

    direct = service.verify_duplicates(paths=paths)
    generic = service.invoke("duplicates.verify", {"paths": [str(path) for path in paths]})
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        http = client.post(
            "/v1/duplicates/verify", json={"paths": [str(path) for path in paths]}, headers=headers
        ).json()
        refused = client.post(
            "/v1/duplicates/verify",
            json={"paths": [str(kept), str(music / "missing.mp3")]},
            headers=headers,
        )
    server = create_mcp_server(service)

    async def call() -> Any:
        return await server.call_tool("duplicates_verify", {"paths": [str(path) for path in paths]})

    mcp = anyio.run(call)

    (group,) = direct["exact_groups"]
    assert sorted(Path(path).name for path in group["members"]) == ["Love Shack.mp3"] * 2
    assert {str(Path(path).parent.name) for path in group["members"]} == {"A", "B"}
    assert direct["named_paths"] is True and direct["fingerprint_digest"] == ""
    assert direct["hashed_members"] == 3 and not direct["cancelled"]
    assert generic["exact_groups"] == direct["exact_groups"] == http["exact_groups"]
    assert refused.status_code == 400
    assert "exact_groups" in json.dumps(mcp.structured_content or {}, default=str)
    with pytest.raises(ValueError, match="either"):
        service.verify_duplicates("d" * 64, paths=paths)
    with pytest.raises(ValueError, match="a fingerprint group or at least two files"):
        service.invoke("duplicates.verify", {})
    with pytest.raises(ValueError, match="at least two different files"):
        service.verify_duplicates(paths=[kept])


def test_the_header_counts_come_from_one_scan_and_match_the_filters(
    library: tuple[AutomationService, Path],
) -> None:
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import InventoryRepository, normalize_path
    from beatneat.domain.library import InventoryFilter

    service, music = library
    first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
    second = _mp3(music / "B" / "Roam.mp3", title="Roam", marker=b"ROAM")
    _mp3(music / "C" / "Deadbeat Club.mp3", title="Deadbeat Club", marker=b"DEAD")
    service.scan(roots=[music])
    _fingerprint(service, [first, second], "e" * 64)
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(second))
            .values(identification_state="identified")
        )

    with service.session_factory() as session:
        inventory = InventoryRepository(session)
        counts = inventory.pipeline_counts(inventory_filter=InventoryFilter())
        separately = {
            name: inventory.count(inventory_filter=InventoryFilter(pipeline=name))
            for name in ("fingerprinted", "ready_to_identify", "identified")
        }
        summary = inventory.pipeline_summary(inventory_filter=InventoryFilter())

    assert counts.summary == summary
    assert counts.summary.total == counts.summary.accounted == 3
    assert counts.summary.fingerprint_ready == separately["fingerprinted"] == 2
    assert counts.ready_to_identify == separately["ready_to_identify"] == 1
    assert counts.identified == separately["identified"] == 1


def test_the_first_page_and_its_count_match_the_two_reads_they_replace(
    library: tuple[AutomationService, Path],
) -> None:
    from beatneat.db.repositories import InventoryRepository
    from beatneat.domain.library import InventoryFilter

    service, music = library
    for index, title in enumerate(("Love Shack", "Roam", "Deadbeat Club", "Channel Z")):
        _mp3(music / f"F{index}" / f"{title}.mp3", title=title, marker=title[:4].encode())
    service.scan(roots=[music])
    _fingerprint(service, [music / "F1" / "Roam.mp3"], "f" * 64)

    filters = [
        InventoryFilter(),
        InventoryFilter(pipeline="fingerprinted"),
        InventoryFilter(pipeline="not_fingerprinted"),
        InventoryFilter(pipeline="failures"),
        InventoryFilter(text="club"),
        InventoryFilter(formats=("mp3",)),
    ]
    with service.session_factory() as session:
        inventory = InventoryRepository(session)
        for inventory_filter in filters:
            for sort_column in (0, 1, 12, 15, 16, 17):
                for descending in (False, True):
                    for limit in (2, 500):
                        expected = (
                            inventory.count(inventory_filter=inventory_filter),
                            inventory.list_page(
                                limit=limit,
                                offset=0,
                                sort_column=sort_column,
                                descending=descending,
                                inventory_filter=inventory_filter,
                            ),
                        )
                        assert (
                            inventory.count_and_page(
                                limit=limit,
                                sort_column=sort_column,
                                descending=descending,
                                inventory_filter=inventory_filter,
                            )
                            == expected
                        ), (inventory_filter, sort_column, descending, limit)


def test_the_audit_progress_counts_on_through_the_whole_albums_groups() -> None:
    from beatneat.automation.duplicate_copy_operations import _offset_progress

    seen: list[tuple[int, int | None, str]] = []
    report = _offset_progress(lambda *args: seen.append(args), 200, 2_000)
    report(25, 2_000, "Look-alike groups compared.")
    report(2_000, 2_000, "Look-alike groups compared.")

    assert [(done, total) for done, total, _message in seen] == [(225, 2_200), (2_200, 2_200)]
