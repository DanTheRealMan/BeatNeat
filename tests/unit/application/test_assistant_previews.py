"""Assistant preview tools expose local cards and keep their authority out of model results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import assistant_tools
from beatneat.domain.assistant import ToolCall


def test_named_genre_preview_uses_only_known_files_and_keeps_the_plan_local() -> None:
    paths = (Path("M:/Music/Artist/Album/Track.mp3"), Path("M:/Music/Other.flac"))
    document = {"confirmation_id": "genre-confirmation", "file_count": 2}
    seen: list[tuple[Path, ...]] = []

    def prepare(targets: tuple[Path, ...]) -> Any:
        seen.append(targets)
        return assistant_tools.GenreRepairPreview(targets, document)

    toolbox = assistant_tools.AssistantToolbox(
        lambda *_: pytest.fail("a genre preview used the read dispatcher"), preview_genres=prepare
    )
    references = [toolbox.track_reference(str(path)) for path in paths]
    tool = "prepare_genre_repair_preview"

    for args in (
        {"tracks": []},
        {"tracks": [str(paths[0])]},
        {"tracks": [*references, "unknown"]},
        {"tracks": references, "confirmation_id": "forged"},
    ):
        assert toolbox.run(ToolCall("refuse", tool, args)).result.is_error
    assert seen == []
    result = toolbox.run(ToolCall("ready", tool, {"tracks": [*references, references[0]]}))
    assert seen == [paths]
    assert result.change_preview.document == document
    assert "genre-confirmation" not in result.result.content
    assert paths[0].name not in result.result.content


def test_review_cover_preview_cannot_choose_an_image_or_resolve_an_arbitrary_path() -> None:
    path = Path("M:/Music/Artist/Album/Track.mp3")
    document = {"confirmation_id": "cover-confirmation", "cohort_paths": [str(path)]}
    seen: list[Path] = []

    def prepare(target: Path) -> Any:
        seen.append(target)
        return assistant_tools.ReviewCoverPreview(
            target, document, b"private image", "private decision"
        )

    toolbox = assistant_tools.AssistantToolbox(
        lambda *_: pytest.fail("a cover preview used the read dispatcher"), preview_cover=prepare
    )
    reference = toolbox.track_reference(str(path))
    tool = "prepare_review_cover_preview"
    for args in ({"track": str(path)}, {"track": reference, "image_path": "M:/picture.png"}):
        assert toolbox.run(ToolCall("refuse", tool, args)).result.is_error
    assert seen == []
    result = toolbox.run(ToolCall("ready", tool, {"track": reference}))
    assert seen == [path]
    assert result.change_preview.image == b"private image"
    for private in ("cover-confirmation", path.name, "private image", "private decision"):
        assert private not in result.result.content


def test_duplicate_preview_uses_only_published_approved_references() -> None:
    key = "private-approved-key"
    waiting = "private-unapproved-key"
    document = {"confirmation_id": "swap-confirmation", "group_keys": [key], "actionable_count": 1}
    seen: list[tuple[str, ...]] = []

    path = "M:/Music/Stored/Approved.mp3"

    def listing(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation == "library.inventory.get":
            assert arguments == {"path": path}
            return {"title": "Stored title", "artist": "Stored artist"}
        assert operation == "library.duplicates.reaudit.proposals"
        assert arguments["states"] == ["approved"]
        return {
            "proposals": [
                {
                    "key": key,
                    "state": "approved",
                    "verdict": "swap",
                    "keep": [{"path": path, "quality": "Lossless"}],
                },
                {"key": waiting, "state": "proposed", "verdict": "swap"},
            ]
        }

    def prepare(keys: tuple[str, ...]) -> Any:
        seen.append(keys)
        return assistant_tools.DuplicateReauditPreview(document)

    toolbox = assistant_tools.AssistantToolbox(listing, preview_swaps=prepare)
    tool = "prepare_duplicate_reaudit_preview"
    assert toolbox.run(ToolCall("refuse", tool, {"swaps": ["d1"]})).result.is_error
    listing_result = toolbox.run(ToolCall("list", "approved_duplicate_swaps", {})).result
    rows = json.loads(listing_result.content)["swaps"]
    assert [row["swap"] for row in rows] == ["d1"]
    assert rows[0]["keep"][0]["title"] == "Stored title"
    assert key not in listing_result.content and waiting not in listing_result.content
    assert path not in listing_result.content and "Approved.mp3" not in listing_result.content
    for args in ({"swaps": []}, {"swaps": [key]}, {"swaps": ["d1"], "approved": False}):
        assert toolbox.run(ToolCall("refuse", tool, args)).result.is_error
    assert seen == []
    result = toolbox.run(ToolCall("ready", tool, {"swaps": ["d1", "d1"]}))
    assert seen == [(key,)]
    assert result.change_preview.document == document
    assert key not in result.result.content and "swap-confirmation" not in result.result.content
