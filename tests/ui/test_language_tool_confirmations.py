"""Localizing a tool's write confirmation leaves the request and result evidence unchanged."""

from types import SimpleNamespace

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import _wait_idle

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.tool_catalog import (
    ArtistNamesTool,
    CommentFramesTool,
    ContentMismatchTool,
    CreditsTool,
    ReleaseIdsTool,
)
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, ToolRow, ToolRunPage

_ROWS = [ToolRow("test/Apply.mp3", ("Apply",), "Recorded reason")]


def _service(**updates):
    def plan(*args, **kwargs):
        return {
            "files": [
                {
                    "path": "test/Apply.mp3",
                    "changes": [{"field": "artist", "before": "Apply", "after": "Files"}],
                }
            ],
            "items": [
                {"path": "test/Apply.mp3", "target_path": "test/Apply.m4a", "status": "ready"}
            ],
            "confirmation_id": "synthetic",
            "recovery_capacity": {"low_disk_warning": True, "message": "Retain {details}"},
            "trailer_comments_restored": 1,
            "merge_plex_artists": True,
            "plex_artist_merges_planned": [{"identity_id": "fake"}],
            **updates,
        }

    return SimpleNamespace(
        preview_artist_name_unify=plan,
        preview_release_id_repair=plan,
        preview_credits_repair=plan,
        preview_comment_frames_repair=plan,
        preview_content_mismatch_rename=plan,
    )


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
@pytest.mark.parametrize(
    "adapter",
    [
        ArtistNamesTool(),
        ReleaseIdsTool(),
        CreditsTool(),
        CommentFramesTool(),
        ContentMismatchTool(),
    ],
)
def test_translated_plans_preserve_identity_and_support_lines(language, adapter) -> None:
    service = _service()
    original = adapter.preview(service, _ROWS)
    applied = ApplyOutcome("original result", "id", 2)
    undo = adapter.undo_spec(applied)
    with using_catalog(load_catalog(language)):
        preview = adapter.preview(service, _ROWS)
        restore = adapter.undo_spec(applied)
        assert preview.context == original.context
        assert preview.count == original.count == 1
        assert preview.lines == original.lines
        assert preview.message != original.message
        for rendered, english in ((preview.spec, original.spec), (restore, undo)):
            assert rendered.title == rendered.confirm_label != english.title
            assert rendered.summary != english.summary
            assert len(rendered.steps) == len(english.steps)
            assert all(a != b for a, b in zip(rendered.steps, english.steps, strict=True))
            assert rendered.kind == english.kind
            assert [(r.track, r.before, r.after, r.tooltip) for r in rendered.rows] == [
                (r.track, r.before, r.after, r.tooltip) for r in english.rows
            ]
        if adapter.key in {"credits", "comment_frames", "release_ids"}:
            assert "Retain {details}" in preview.spec.problems[0]
            assert preview.spec.problems != original.spec.problems
            blocked = adapter.preview(
                _service(recovery_capacity={"allowed": False, "message": "Opaque reason"}), _ROWS
            )
            assert blocked.spec is None
            assert "Opaque reason" in blocked.message
            assert "backup folder" not in blocked.message


def test_worker_uses_the_viewers_catalog_and_cancel_still_blocks_the_write(qtbot: QtBot) -> None:
    confirms = []
    service = _service()
    with using_catalog(load_catalog("de")):
        page = ToolRunPage(
            lambda: service, confirm=lambda _parent, spec: confirms.append(spec) or False
        )
        qtbot.addWidget(page)
        tool = ReleaseIdsTool()
        page.open_tool(tool, last_audit=None)
        page._on_done("audit", AuditOutcome(tuple(_ROWS), "Service headline", "Service note", 1))
        page.preview()
        _wait_idle(qtbot, page)
        assert page.apply_button.isEnabled()
        page.apply()
        assert not page.busy
        assert len(confirms) == 1
        assert "1 Datei" in confirms[0].title
        assert "nothing was written" not in page.message_label.text()
        assert page.rows[0].cells == ("Apply",)
