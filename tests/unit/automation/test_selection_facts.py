"""Synthetic Library selections, including the generic command-line dispatch."""

from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory


def populate(factory: SessionFactory, count: int) -> None:
    with factory.begin() as session:
        session.execute(
            text("""
            WITH RECURSIVE numbers(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM numbers WHERE i < :n)
            INSERT INTO inventory_records
            (id,path,normalized_path,filename,size_bytes,modified_time_ns,status,discovered_at,
             title,artist,album,genre,year,track_number,metadata_state,review_state,
             artwork_count,duration_seconds, fingerprint_state,provider_lookup_state,
             identification_state,recording_confidence_band,release_confidence_band,candidate_count)
            SELECT i,'music/'||i,'music/'||i,i||'.mp3',8500000,1,'ok',CURRENT_TIMESTAMP,
                'Song '||i,'Artist '||((i-1)%42800/2),'Album '||((i-1)%55800/2),
                CASE WHEN i<=20000 THEN 'Folk' ELSE 'Jazz' END,
                CASE WHEN i<=2 THEN 2009 END,i,'read',
                CASE WHEN i<=2 THEN 'required' ELSE 'not_ready' END,0,
                CASE WHEN i!=3 THEN 210 END,'not_started','not_started','not_started',
                'unmatched','unmatched',0
            FROM numbers
        """),
            {"n": count},
        )


@pytest.mark.allow_loopback
def test_same_read_on_every_surface(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        populate(service.session_factory, 500)
        op = "library.selection.summary"
        pair = {"ids": [2, 1, 2]}
        result = service.invoke(op, pair)
        assert result["count"] == result["review_count"] == 2
        assert result["states"] == {"ready": 2}
        assert result["artists"] == result["albums"] == 1
        assert result["duration_seconds"] == 420
        assert result["size_bytes"] == 17000000
        assert result["same"] == {
            "artist": "Artist 0",
            "album": "Album 0",
            "genre": "Folk",
            "year": 2009,
        }
        assert result["different"] == ["title", "track_number"]
        assert service.invoke(op, {"ids": []})["count"] == 0
        assert service.invoke(op, {"ids": [1]})["count"] == 1
        assert service.invoke(op, {"ids": [1, 501]})["missing"] == 1
        many = service.invoke(op, {"filter": {"genre": "Folk"}, "excluded_ids": [2]})
        assert many["count"] == 499 and many["unknown_lengths"] == 1
        assert many["same"] == {"genre": "Folk"}
        assert many["states"] == {"ready": 1, "read": 498}
        assert service.invoke(op, {"filter": {}})["count"] == 500
        for bad in (
            {},
            {"ids": [0]},
            {"ids": [True]},
            {"ids": [], "filter": {}},
            {"filter": {"unknown": 1}},
            {"ids": [1], "excluded_ids": [2]},
        ):
            with pytest.raises(ValueError):
                service.invoke(op, bad)
        with TestClient(create_api_app(service, api_token="synthetic")) as client:
            answer = client.post(
                "/v1/library/selection/summary",
                json=pair,
                headers={"Authorization": "Bearer synthetic"},
            )
            assert answer.json() == result
        server = create_mcp_server(service)

        async def read() -> None:
            reply = await server.call_tool("library_selection_summary", pair)
            assert reply.structured_content == result

        anyio.run(read)
    finally:
        service.close()
