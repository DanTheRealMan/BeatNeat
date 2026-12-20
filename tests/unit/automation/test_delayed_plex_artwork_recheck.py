"""Full Auto re-checks album posters after Plex settles and re-syncs only reverted artwork."""

from pathlib import Path
from typing import Any

from beatneat.automation.service import AutomationService


def _service(statuses: dict[str, str], calls: list[tuple[str, Any]]) -> AutomationService:
    service = AutomationService.__new__(AutomationService)

    def compare_plex(paths, **kwargs):
        calls.append(("compare", [str(path) for path in paths], kwargs))
        return {
            "items": [
                {"source_path": str(path), "artwork_content_status": statuses[str(path)]}
                for path in paths
            ]
        }

    def preview_plex_sync(paths, **kwargs):
        calls.append(("preview", [str(path) for path in paths], kwargs))
        return {"confirmation_id": "confirm-1"}

    def execute_plex_sync(paths, **kwargs):
        calls.append(("execute", [str(path) for path in paths], kwargs))
        # Plex shows the uploaded cover afterwards (0.8.1 fetches the poster back).
        for path in paths:
            statuses[str(path)] = "same_image"
        return {"status": "accepted"}

    service.compare_plex = compare_plex  # type: ignore[method-assign]
    service.preview_plex_sync = preview_plex_sync  # type: ignore[method-assign]
    service.execute_plex_sync = execute_plex_sync  # type: ignore[method-assign]
    return service


def test_converged_posters_need_no_resync() -> None:
    calls: list[tuple[str, Any]] = []
    service = _service({"a.mp3": "same_image"}, calls)

    result = service._delayed_plex_artwork_recheck([Path("a.mp3")], delay_seconds=0.01)

    assert result == {
        "status": "converged",
        "checked_count": 1,
        "reverted_count": 0,
        "reverted_paths": [],
    }
    assert [name for name, *_ in calls] == ["compare"]
    assert calls[0][2]["verify_artwork_content"] is True


def test_reverted_posters_are_resynchronized_artwork_only() -> None:
    calls: list[tuple[str, Any]] = []
    service = _service({"a.mp3": "same_image", "b.mp3": "different_image"}, calls)

    result = service._delayed_plex_artwork_recheck(
        [Path("a.mp3"), Path("b.mp3")], delay_seconds=0.01
    )

    assert result is not None
    assert result["status"] == "resynchronized"
    assert result["reverted_paths"] == ["b.mp3"]
    assert result["resync_status"] == "accepted"
    execute = next(call for call in calls if call[0] == "execute")
    assert execute[1] == ["b.mp3"]
    assert execute[2]["allowed_fields"] == {"artwork"}
    assert execute[2]["confirmation_id"] == "confirm-1"


def test_disabled_delay_skips_and_failures_are_reported_not_raised() -> None:
    calls: list[tuple[str, Any]] = []
    service = _service({}, calls)
    assert service._delayed_plex_artwork_recheck([Path("a.mp3")], delay_seconds=0) is None
    assert calls == []

    def broken(paths, **kwargs):
        raise RuntimeError("Plex unavailable")

    service.compare_plex = broken  # type: ignore[method-assign]
    result = service._delayed_plex_artwork_recheck([Path("a.mp3")], delay_seconds=0.01)
    assert result == {"status": "failed", "checked_count": 1, "message": "Plex unavailable"}
