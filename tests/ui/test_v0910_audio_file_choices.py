"""The file someone ticked is recognizable all the way to the question."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from beatneat.ui import repair_files_tool as repair
from beatneat.ui.content_mismatch_tool import ContentMismatchTool


def _copies(folder: Path) -> tuple[Path, ...]:
    return tuple(folder / place / "Album" / "Song.mp3" for place in ("Original", "Copy"))


def test_repair_keeps_the_distinguishing_folder_even_when_only_one_is_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _copies(tmp_path)
    service = Mock()
    tool = repair.RepairFilesTool(
        paths, len(paths), service_factory=lambda: service, blocker=lambda _: None
    )
    monkeypatch.setattr(repair, "still_in_library", lambda _factory, chosen: set(chosen))

    def plan(chosen: list[Path], **_options: object) -> dict[str, object]:
        return {
            "confirmation_id": "trial",
            "items": [
                {
                    "path": str(path),
                    "status": "ready",
                    "repairs": [{"kind": "final_frames", "status": "ready"}],
                }
                for path in chosen
            ],
        }

    service.preview_repair_files.side_effect = plan
    monkeypatch.setattr(
        tool, "_looks", lambda _service, chosen, *_: map(repair.seen, plan(chosen)["items"])
    )
    query = {"scope": repair.SELECTED, "final_frames": True}
    result = tool.audit(service, lambda *_: None, lambda: False, query=query)
    row, other = result.rows
    assert "Original" in row.cells[0] and "Copy" in other.cells[0]
    assert row.key == str(paths[0]) and tool.why(row).path == row.key
    preview = tool.preview(service, [row], query=query)
    assert preview.spec and preview.spec.rows[0].track == row.cells[0]
    assert preview.spec.rows[0].tooltip == str(paths[0])


def test_wrong_extensions_do_not_hide_the_folder_or_promise_plex_updates(tmp_path: Path) -> None:
    paths = _copies(tmp_path)
    tool = ContentMismatchTool()
    service = Mock()
    service.content_mismatch_audit.return_value = {
        "items": [
            {
                "path": str(path),
                "suggested_path": str(path.with_suffix(".flac")),
                "content": "flac",
                "next_step": {"operation": "library.content_mismatch.rename.preview"},
            }
            for path in paths
        ],
        "counts": {"checked": 2, "to_rename": 2, "mismatched": 2},
    }
    row, other = tool.audit(service, lambda *_: None, lambda: False).rows
    assert "Original" in row.cells[0] and "Copy" in other.cells[0]
    service.preview_content_mismatch_rename.return_value = {
        "confirmation_id": "trial",
        "items": [
            {
                "path": str(paths[0]),
                "status": "ready",
                "target_path": str(paths[0].with_suffix(".flac")),
            }
        ],
    }
    preview = tool.preview(service, [row])
    assert preview.spec and preview.spec.rows[0].track == row.cells[0]
    assert "If" in tool.why(row).note and tool.why(row).note in preview.spec.summary
