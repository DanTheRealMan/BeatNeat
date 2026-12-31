"""0.9.9: Files named as another format on the redesigned page.

A row shows only what changes, the extension; a file that keeps its name says why in the detail
pane and can't be ticked; the counts cover every file, listed or not; the folder narrows the
check; a paused check reads on after the last file it read; Undo gives the old name back. The
last test renames a generated file.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from tests.ui.tool_pages import apply, folder_holds, headers, idle, open_page, without_all
from tests.unit.automation import test_v08xc_content_mismatch_rename as rename_library

from beatneat.ui.tool_catalog import ContentMismatchTool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW

UNDO_ID = "d" * 32
_FOLDER = "M:\\Music\\Tide Pool\\"
_STEP = {"operation": "library.content_mismatch.rename.preview"}


def _item(name: str, new: str, content: str = "mp4", **more: Any) -> dict[str, Any]:
    return {
        "path": _FOLDER + name,
        "kind": "content_mismatch",
        "content": content,
        "content_label": f"the {content} label",
        "suggested_path": _FOLDER + new,
        "suggested_path_exists": False,
        "suggested_path_in_inventory": False,
        "suggested_path_claimed": False,
        **more,
    }


_AAC = _item("04 Coral Static.mp3", "04 Coral Static.m4a", next_step=_STEP)
_WEBM = _item("05 Low Tide.webm", "05 Low Tide.mka", "matroska", kind="mka_name", next_step=_STEP)
_LAYER_2 = _item(
    "14 Tidewater.mp3",
    "14 Tidewater.mp2",
    "mpeg_layer_2",
    next_step={"operation": "library.mp2_in_mp3.preview"},
)
# Its name is taken on disk by a file the Library does not know: the audit still names the step.
_TAKEN = _item("06 Cinder.mp3", "06 Cinder.m4a", suggested_path_exists=True, next_step=_STEP)
_CLAIMED = _item("07 Twins.mp3", "07 Twins.m4a", suggested_path_claimed=True)
_VIDEO = _item("08 Clip.mp3", "08 Clip.mkv", "matroska", matroska_tracks="not_audio_only")
_TRACKS = _item("09 Haze.mp3", "09 Haze.mkv", "matroska", matroska_tracks="tracks_unreadable")
_WAV = _item("02 Static Bloom.mp3", "02 Static Bloom.wav", "wav")
_ITEMS = [_AAC, _WEBM, _LAYER_2, _TAKEN, _CLAIMED, _VIDEO, _TRACKS, _WAV]


class _Service:
    def __init__(
        self,
        items: list[dict[str, Any]],
        *,
        more: int = 0,
        pause_at: int = 0,
        scanned: str = "done",
    ) -> None:
        self.items, self.more, self.pause_at, self.scanned = items, more, pause_at, scanned
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.renamed: set[Path] = set()

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def content_mismatch_audit(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("audit", kwargs))
        if "paths" in kwargs:  # after a write: a renamed file is gone from its old name
            here = set(kwargs["paths"]) - self.renamed
            return {"items": [item for item in self.items if Path(item["path"]) in here]}
        total = 100
        read = total
        if self.pause_at and kwargs["checkpoint"] is None:
            read = self.pause_at
            deadline = time.monotonic() + 20
            while not kwargs["is_cancelled"]() and time.monotonic() < deadline:
                time.sleep(0.005)
            kwargs["save_checkpoint"]({"checked": read})
        items = self.items if read == total else self.items[:1]
        renames = sum(
            item.get("next_step") is _STEP and not item["suggested_path_exists"] for item in items
        )
        return {
            "cancelled": read < total,
            "counts": {
                "files": total,
                "checked": read,
                "mismatched": len(items) - 1 + self.more,
                "mka_names": 1,
                "mka_left_out": {"not_audio_only": 2, "tracks_unreadable": 1},
                "to_rename": renames + self.more,
            },
            "items": items,
            "truncated": bool(self.more),
        }

    def preview_content_mismatch_rename(self, paths: list[Path]) -> dict[str, Any]:
        self.calls.append(("preview", {"paths": paths}))
        by_path = {Path(item["path"]): item for item in self.items}
        return {
            "items": [
                {
                    "path": str(path),
                    "kind": by_path[path]["kind"],
                    "target_path": by_path[path]["suggested_path"],
                    "status": "ready",
                }
                for path in paths
            ],
            "confirmation_id": "c" * 32,
            "recovery_capacity": {"allowed": True},
        }

    def execute_content_mismatch_rename(self, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("execute", {"paths": paths, **kwargs}))
        self.renamed = set(paths)
        targets = {Path(item["path"]): item["suggested_path"] for item in self.items}
        return {
            "file_count": len(paths),
            "changes": [{"source": str(path), "target": targets[path]} for path in paths],
            "playlist_edits": [{}, {}],
            "registration": {"scan": self.scanned},
            "undo": {"available": True, "operation_id": UNDO_ID},
        }

    def undo_content_mismatch_rename(self, operation_id: str) -> dict[str, Any]:
        self.calls.append(("undo", {"operation_id": operation_id}))
        restored = [str(path) for path in self.renamed]
        self.renamed = set()
        return {"restored_count": len(restored), "restored_paths": restored}


def _checked(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, ContentMismatchTool(), **more)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def _chips(page: ToolRunPage) -> dict[str, int | None]:
    chips = page._view.chips["show"]
    return without_all({chip.value: chips.count(chip.value) for chip in chips.chips})


def _shown(page: ToolRunPage) -> list[tuple[str, ...]]:
    return [
        tuple(page.table.item(row, column).text() for column in (1, 2, 3))
        for row in range(page.table.rowCount())
    ]


def test_the_list_shows_the_extension_that_changes_and_what_the_file_holds(qtbot: Any) -> None:
    service = _Service(_ITEMS)
    page, _specs = open_page(qtbot, service, ContentMismatchTool())
    assert on_new_page(page.adapter)
    assert page._view.shell.steps.facts[0].text() == "The whole library"
    assert "BeatNeat can't write their tags" in page.empty_state.state.message()
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)

    assert service.called("audit")[0]["roots"] is None
    summary = page._view.shell.summary
    assert summary.headline_label.text() == (
        "2 files can be named after what they hold · 6 can't be put right here · "
        "1 could not be read"
    )
    note = summary.note_label.text()
    assert "Read 100 files. Nothing was written." in note
    assert "2 .webm or .mkv files with video or subtitles keep their name." in note
    assert "1 .webm or .mkv file whose tracks can't be read keeps its name." in note
    assert _chips(page) == {"rename": 2, "keep": 6, "unreadable": 1}
    assert headers(page)[1:] == ["File", "Holds", "Extension"]
    assert _shown(page) == [
        ("04 Coral Static.mp3", "AAC or ALAC", ".mp3 → .m4a"),
        ("05 Low Tide.webm", "WebM, only audio", ".webm → .mka"),
    ]
    assert page.current_step() == PAGE_REVIEW

    page._view.chips["show"].buttons["keep"].click()
    assert [row[1:] for row in _shown(page)] == [
        ("MPEG Layer II", "Left out: Needs converting"),
        ("AAC or ALAC", "Left out: Name taken"),
        ("AAC or ALAC", "Left out: Same new name"),
        ("Matroska or WebM", "Left out: Not only audio"),
        ("Matroska or WebM", "Left out: Can't be read"),
        ("WAV", "Left out: Needs converting"),
    ]
    assert not any(row.selectable for row in page.rows[2:])


def test_uncertain_and_library_only_names_are_not_disk_collisions(qtbot: Any) -> None:
    uncertain = dict(_TAKEN, suggested_path_unchecked=True)
    listed = dict(_AAC, suggested_path_in_inventory=True)
    page, _ = _checked(qtbot, _Service([uncertain, listed]))
    assert not any(row.selectable for row in page.rows)
    assert {row.left_out for row in page.rows} == {"Name not checked", "Already in Library"}


def test_the_pane_gives_the_whole_name_and_why_the_others_keep_theirs(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ITEMS))
    whys = [page.adapter.why(row) for row in page.rows]
    [(label, change)] = whys[0].changes
    assert (label, change.now, change.after) == (
        "File name",
        "04 Coral Static.mp3",
        "04 Coral Static.m4a",
    )
    assert whys[0].facts == (("Holds", "AAC or ALAC"),)
    assert "Only the extension changes." in whys[0].text
    assert "stars and plays follow it" in whys[0].note
    assert "Plex, Jellyfin, Emby and Navidrome skip .webm and .mkv files" in whys[1].text
    for why, words in zip(
        whys[2:],
        (
            "MPEG audio (Layer II)",
            "The name 06 Cinder.m4a is taken.",
            "would take the name 07 Twins.m4a too",
            "video, subtitles or another track",
            "can't read which tracks",
            "would leave the Library",
        ),
        strict=True,
    ):
        assert words in why.text and not why.changes and not why.note


def test_counts_cover_files_beyond_the_listed_ones(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ITEMS, more=6_000))
    assert _chips(page) == {"rename": 6_002, "keep": 6, "unreadable": 1}
    headline = page._view.shell.summary.headline_label.text()
    assert headline.startswith("6,002 files can be named after what they hold · 6 can't be put")


def test_rename_plans_the_ticked_files_asks_once_and_undo_gives_the_names_back(
    qtbot: Any,
) -> None:
    service = _Service(_ITEMS)
    page, specs = _checked(qtbot, service)
    assert page.apply_button.text() == "Rename 2 files…"
    apply(qtbot, page)
    [spec] = specs
    assert spec.title == "Rename 2 files"
    assert "04 Coral Static.mp3" in spec.scope and spec.can_undo
    assert [(row.before, row.after) for row in spec.rows] == [
        ("04 Coral Static.mp3", "04 Coral Static.m4a"),
        ("05 Low Tide.webm", "05 Low Tide.mka"),
    ]
    paths = [Path(_AAC["path"]), Path(_WEBM["path"])]
    assert service.called("preview")[0]["paths"] == paths
    [written] = service.called("execute")
    assert written["paths"] == paths and written["confirmation_id"] == "c" * 32
    message = page._view.shell.outcome.message_label.text()
    assert message == "Renamed 2 files. 2 playlist files follow the new names."
    assert "05 Low Tide.mka" in page._view.shell.outcome.accessibleName()
    assert page.current_step() == PAGE_DONE
    # Only the two old names are looked at again: they are gone, so their rows go.
    assert [call.get("paths") for call in service.called("audit")] == [None, paths]
    assert _chips(page) == {"rename": 0, "keep": 6, "unreadable": 1}

    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert specs[1].title == "Undo 2 files"
    assert "05 Low Tide.mka" in specs[1].scope
    assert "05 Low Tide.webm" in page._view.shell.outcome.accessibleName()
    assert service.called("undo") == [{"operation_id": UNDO_ID}]
    assert len(service.called("audit")) == 3 and _chips(page) == {
        "rename": 2,
        "keep": 6,
        "unreadable": 1,
    }
    assert [Path(row.key) for row in page.rows][:2] == paths  # where they were


def test_a_failed_scan_after_the_rename_is_said(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ITEMS, scanned="OSError: gone"))
    apply(qtbot, page)
    assert any("Scan their folders" in text for text in page._applied.problems)


def test_a_folder_narrows_the_check_and_a_paused_one_reads_on(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, more=True)
    service = _Service(_ITEMS, pause_at=40)
    page, _specs = open_page(qtbot, service, ContentMismatchTool())
    page.set_filter_values({"folder": "M:/Music/Tide Pool"})
    field = page.findChild(QLineEdit, "toolRunFilter_folder")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(service.calls))
    page.pause_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 1)
    assert service.called("audit")[0]["roots"] == [Path("M:/Music/Tide Pool")]
    assert page._view.shell.steps.facts[0].text() == "M:/Music/Tide Pool"

    page._view.shell.run_line.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == len(_ITEMS))
    assert service.called("audit")[1]["checkpoint"] == {"checked": 40}
    assert _chips(page) == {"rename": 2, "keep": 6, "unreadable": 1}


@rename_library.needs_ffmpeg
def test_a_real_file_is_renamed_and_named_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = rename_library._aac_under_mp3(tmp_path / "Music" / "Tide Pool" / "04 Coral Static.mp3")
    renamed = song.with_suffix(".m4a")
    service, _playlists, _synced = rename_library._service(tmp_path, monkeypatch)
    try:
        page, _specs = _checked(qtbot, service)
        assert _chips(page) == {"rename": 1, "keep": 0, "unreadable": 0}
        written = song.read_bytes()
        apply(qtbot, page)
        assert renamed.read_bytes() == written and not song.exists()
        assert not page.rows and _chips(page) == {"rename": 0, "keep": 0, "unreadable": 0}
        page.undo_button.click()
        idle(qtbot, page, song.exists)
        assert song.read_bytes() == written and not renamed.exists()
        assert len(page.rows) == 1 and _chips(page) == {"rename": 1, "keep": 0, "unreadable": 0}
    finally:
        service.close()
