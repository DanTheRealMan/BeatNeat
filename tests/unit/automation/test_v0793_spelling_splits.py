"""0.7.93 (finding 4): spelling splits between written files and Plex.

After a tranche's writes Plex's check found tracks whose tags differ from the Plex album or album
artist only by spelling (Plex had merged each into an existing album or artist). The
rule: an artist is spelled as Plex names it, album titles converge to the Library's / Plex's
spelling. ``library.spelling_splits.audit`` lists them from a live ``plex.check`` or the stored
Plex view (the tranche jobs' checks); ``.rewrite.preview`` / ``.execute`` write Plex's spelling
through the normal approve-values + Apply path; a joint credit is reported, never rewritten.

The UAT sandbox's synthetic file and synthetic Plex check documents only.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.tranche_repository import TrancheJobRepository
from beatneat.domain.spelling_splits import (
    classify_split,
    joint_credit_acts,
    same_spelling,
    spelling_differences,
    spelling_key,
)

pytestmark = pytest.mark.allow_loopback

ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
LEFT = "\N{LEFT DOUBLE QUOTATION MARK}"
RIGHT = "\N{RIGHT DOUBLE QUOTATION MARK}"
RATIO = "\N{RATIO}"


# ---- the classification (domain) ---


@pytest.mark.parametrize(
    ("field", "file_value", "plex_value", "kind", "differences"),
    [
        (
            "album",
            "The Chicago Transit Authority",
            "Chicago Transit Authority",
            "spelling",
            ("leading_the",),
        ),
        (
            "artist",
            "S\N{LATIN SMALL LETTER E WITH ACUTE}rgio Mendes",
            "Sergio Mendes",
            "spelling",
            ("diacritics",),
        ),
        ("album_artist", "Nilsson", "Harry Nilsson", "name_form", ()),
        ("artist", "Thirty Eight Special", "38 Special", "spelling", ("numerals",)),
        (
            "album",
            f"{ELLIPSIS}{LEFT}Let Me Sing{RIGHT}",
            '... "Let Me Sing"',
            "spelling",
            ("quotes", "ellipsis", "spacing"),
        ),
        (
            "album",
            f"Miss E{ELLIPSIS} So Addictive",
            "Miss E ...So Addictive",
            "spelling",
            ("ellipsis", "spacing"),
        ),
        ("album", f"Act {RATIO} Part One", "Act: Part One", "spelling", ("colon", "spacing")),
        ("artist", "Simon and Garfunkel", "Simon & Garfunkel", "spelling", ("and",)),
        ("album", "ABBA Gold", "Abba Gold", "spelling", ("case",)),
        ("artist", "Jimmy Gilmer & The Fireballs", "The Fireballs", "credit_differs", ()),
        ("album_artist", "The Fireballs", "Jimmy Gilmer & The Fireballs", "credit_differs", ()),
        ("artist", "Prince", "Prince Buster", None, ()),
        ("album", "Rumours", "Tusk", None, ()),
        ("artist", "Brasil '65", "Brasil '66", None, ()),
        ("album", "Nilsson", "Harry Nilsson", None, ()),  # a name form only for an artist
        ("album", "Same", "Same", None, ()),
    ],
)
def test_classify_split(
    field: str,
    file_value: str,
    plex_value: str,
    kind: str | None,
    differences: tuple[str, ...],
) -> None:
    assert classify_split(field, file_value, plex_value) == kind
    if kind == "spelling":
        assert spelling_differences(file_value, plex_value) == differences


def test_spelling_keys() -> None:
    assert spelling_key("Thirty Eight Special") == spelling_key("38 Special") == "38special"
    assert spelling_key("Twenty-One Pilots") == spelling_key("21 Pilots")
    assert same_spelling("Sergio Mendes", "S\N{LATIN SMALL LETTER E WITH ACUTE}rgio Mendes")
    assert not same_spelling("", "")
    assert joint_credit_acts("Jimmy Gilmer & The Fireballs") == ("Jimmy Gilmer", "The Fireballs")
    assert joint_credit_acts("The Fireballs") == ()


# ---- the operations ---


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0793-spelling-splits")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "online_lookup_enabled": False,
                "embed_artwork": False,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": False,
            }
        )
        yield opened
    finally:
        opened.close()


def _record(service: AutomationService) -> InventoryRecordModel:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        return record


def _stored(service: AutomationService, path: str, differences: dict[str, Any]) -> str:
    """A tranche job whose written item kept a Plex check with these differences."""

    tranche_id = uuid.uuid4().hex
    with service.session_factory.begin() as session:
        repository = TrancheJobRepository(session)
        repository.insert(
            tranche_id=tranche_id,
            name="group-34",
            document_sha256="0" * 64,
            settings={},
            steps={"receipt": {"status": "completed"}},
            items=[{"index": 0, "path": path, "current_path": path, "decision": "automatic"}],
        )
        repository.update_item(
            tranche_id,
            0,
            state="written",
            outcome="applied",
            detail={"plex": {"status": "different", "differences": differences}},
        )
    return tranche_id


def test_the_stored_view_lists_spelling_and_credit_splits(service: AutomationService) -> None:
    record = _record(service)
    tranche_id = _stored(
        service,
        record.path,
        {
            "album": {"file": "Synthetic Source Album", "plex": "The Synthetic Source Album"},
            "album_artist": {"file": "MP3 Cleaner UAT", "plex": "MP3 Cleaner U.A.T."},
            "artist": {"file": "MP3 Cleaner UAT", "plex": "Jimmy Gilmer & MP3 Cleaner UAT"},
        },
    )

    result = service.invoke("library.spelling_splits.audit", {})

    assert result["source"] == "stored"
    (item,) = result["items"]
    assert item["path"] == record.path and item["tranche_id"] == tranche_id
    assert item["fields"]["album"]["kind"] == "spelling"
    assert item["fields"]["album"]["differences"] == ["leading_the"]
    assert item["fields"]["album_artist"]["kind"] == "spelling"
    assert item["fields"]["artist"]["kind"] == "credit_differs"
    # A credit is reported, never proposed.
    assert item["proposed"] == {
        "album": "The Synthetic Source Album",
        "album_artist": "MP3 Cleaner U.A.T.",
    }
    assert item["credit_differs"] == ["artist"]
    assert result["counts"] == {"spelling": 2, "name_form": 0, "credit_differs": 1}
    assert result["next_step"]["operation"] == "library.spelling_splits.rewrite.preview"
    assert result["media_changed"] is False


def test_a_stale_stored_observation_is_left_out(service: AutomationService) -> None:
    record = _record(service)
    _stored(
        service,
        record.path,
        {"album": {"file": "An Older Album Title", "plex": "The Older Album Title"}},
    )
    assert service.invoke("library.spelling_splits.audit", {})["items"] == []


def test_a_different_name_is_no_spelling_split(service: AutomationService) -> None:
    record = _record(service)
    _stored(service, record.path, {"album": {"file": "Synthetic Source Album", "plex": "Tusk"}})
    assert service.invoke("library.spelling_splits.audit", {})["count"] == 0


def test_a_live_plex_check_of_the_paths(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _record(service)
    calls: list[list[Path]] = []

    def plex_check(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        calls.append(list(paths))
        return {
            "items": [
                {
                    "path": record.path,
                    "status": "different",
                    "differences": {
                        "album_artist": {"file": "Nilsson", "plex": "Harry Nilsson"},
                    },
                    "album_differences": {
                        "title": {
                            "file": f"Miss E{ELLIPSIS} So Addictive",
                            "plex": "Miss E ...So Addictive",
                        }
                    },
                }
            ]
        }

    monkeypatch.setattr(service, "plex_check", plex_check)

    result = service.invoke(
        "library.spelling_splits.audit", {"paths": [record.path], "source": "live"}
    )

    assert calls == [[Path(record.path)]]
    (item,) = result["items"]
    assert item["source"] == "live"
    assert item["fields"]["album_artist"]["kind"] == "name_form"
    assert item["fields"]["album"]["kind"] == "spelling"
    # 0.7.95 (ruling cg, artist_name_release_billing = release_credit): "Nilsson" is the
    # release's own billing of Plex's "Harry Nilsson", kept, not proposed.
    assert item["proposed"] == {"album": "Miss E ...So Addictive"}
    assert item["fields"]["album_artist"]["basis"] == "release_billing_kept"
    assert "album_artist" in item["kept"]

    service.update_settings({"artist_name_release_billing": "plex_name"})
    result = service.invoke(
        "library.spelling_splits.audit", {"paths": [record.path], "source": "live"}
    )
    (item,) = result["items"]
    assert item["proposed"] == {
        "album": "Miss E ...So Addictive",
        "album_artist": "Harry Nilsson",
    }


def test_a_misfiled_name_form_is_not_proposed(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _record(service)
    monkeypatch.setattr(
        service,
        "plex_check",
        lambda paths, **_kwargs: {
            "items": [
                {
                    "path": record.path,
                    "status": "misfiled",
                    "differences": {"album_artist": {"file": "Nilsson", "plex": "Harry Nilsson"}},
                }
            ]
        },
    )
    (item,) = service.invoke(
        "library.spelling_splits.audit", {"paths": [record.path], "source": "live"}
    )["items"]
    assert item["proposed"] is None


def test_a_live_check_needs_paths(service: AutomationService) -> None:
    with pytest.raises(ValueError, match="paths"):
        service.invoke("library.spelling_splits.audit", {"source": "live"})
    with pytest.raises(ValueError, match="source"):
        service.invoke("library.spelling_splits.audit", {"source": "elsewhere"})


def test_the_rewrite_writes_plexs_spelling(service: AutomationService) -> None:
    record = _record(service)
    source = Path(record.path)
    _stored(
        service,
        record.path,
        {
            "album": {"file": "Synthetic Source Album", "plex": "The Synthetic Source Album"},
            "album_artist": {"file": "MP3 Cleaner UAT", "plex": "MP3 Cleaner U.A.T."},
            "artist": {"file": "MP3 Cleaner UAT", "plex": "Jimmy Gilmer & MP3 Cleaner UAT"},
        },
    )
    before = source.read_bytes()

    preview = service.invoke("library.spelling_splits.rewrite.preview", {"paths": [str(source)]})
    assert preview["executable"] is True and preview["confirmation_id"]
    assert source.read_bytes() == before  # the preview writes nothing
    with pytest.raises(ValueError, match="does not match"):
        service.invoke(
            "library.spelling_splits.rewrite.execute",
            {"paths": [str(source)], "confirmation_id": "0" * 32},
        )
    result = service.invoke(
        "library.spelling_splits.rewrite.execute",
        {
            "paths": [str(source)],
            "confirmation_id": preview["confirmation_id"],
            "synchronize_plex": False,
        },
    )

    assert result["counts"] == {"written": 1, "skipped": 0, "total": 1}
    (written,) = result["written"]
    target = Path(written["target_path"] or source)
    assert target.name == source.name
    tags = ID3(target)
    assert str(tags["TALB"]) == "The Synthetic Source Album"
    assert str(tags["TPE2"]) == "MP3 Cleaner U.A.T."
    assert str(tags["TPE1"]) == "MP3 Cleaner UAT"  # the credit is never rewritten
    assert written["operation_id"]
    # The stored observation is stale now: the file carries Plex's spelling.
    remaining = service.invoke("library.spelling_splits.audit", {})["items"]
    assert all(set(item["fields"]) == {"artist"} for item in remaining)


TOKEN = "spelling-splits-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def test_every_interface_reaches_the_operations(service: AutomationService) -> None:
    record = _record(service)
    _stored(
        service,
        record.path,
        {"album": {"file": "Synthetic Source Album", "plex": "The Synthetic Source Album"}},
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audit = client.post("/v1/library/spelling-splits/audit", json={}, headers=HEADERS)
        assert audit.status_code == 200, audit.text
        assert audit.json()["count"] == 1
        preview = client.post(
            "/v1/library/spelling-splits/rewrite/preview",
            json={"paths": [record.path]},
            headers=HEADERS,
        )
        assert preview.status_code == 200 and preview.json()["confirmation_id"]
        refused = client.post(
            "/v1/library/spelling-splits/audit", json={"source": "nowhere"}, headers=HEADERS
        )
        assert refused.status_code == 422

    async def call() -> Any:
        async with Client(create_mcp_server(service)) as mcp:
            return await mcp.call_tool("library_spelling_splits_audit", {})

    result = asyncio.run(call())
    document = json.loads(result.content[0].text)
    assert document["count"] == 1
    capabilities = {
        entry["name"]: entry for entry in service.invoke("system.capabilities", {})["operations"]
    }
    for name in (
        "library.spelling_splits.audit",
        "library.spelling_splits.rewrite.preview",
        "library.spelling_splits.rewrite.execute",
    ):
        assert name in capabilities
    assert capabilities["library.spelling_splits.rewrite.execute"]["mutates_media"] is True
