"""A choice about unread moves can request a new preview, never authorize a tag write."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox

from beatneat.ui import navidrome_tag_choice
from beatneat.ui.tag_editor_dialog import TagEditorDialog
from beatneat.ui.tag_import_dialog import TagImportDialog
from beatneat.ui.write_confirmation import StructuredWriteDialog

_FLAG = "navidrome_write_now"


class _Service:
    def __init__(self, tracks):
        self.tracks = tracks
        self.previews: list[dict[str, Any]] = []
        self.writes: list[dict[str, Any]] = []
        self.operation_runs = SimpleNamespace(background=False)
        self._page = {}

    def derived_writes_allowed(self) -> bool:
        return True

    def invoke(self, operation, arguments):
        if operation == "library.tags.batch.items":
            return self._page
        if operation.endswith(".apply"):
            self.writes.append(arguments)
            written = {"status": "written", "written": 1, "chunks_written": 1}
            if operation == "library.tags.batch.apply":
                return {"status": "completed", "result": written}
            return written
        assert operation.endswith(".preview")
        if arguments.get("match_only"):
            return {"items": [], "unmatched": []}
        self.previews.append(arguments)
        paths = (
            [str(path) for _, path in self.tracks]
            if operation == "library.tags.import.preview"
            else [row["path"] for row in arguments["tracks"]]
        )
        items = [
            {
                "path": path,
                "line": index,
                "changes": [{"field": "title", "before": ["Before"], "after": ["After"]}],
            }
            for index, path in enumerate(paths, 2)
        ]
        preview = {
            "status": "ready",
            "selection_count": len(paths),
            "write_count": len(paths),
            "confirmation_id": f"preview-{len(self.previews)}",
            "items": items,
        }
        unread = str(self.tracks[-1][1])
        if unread in paths:
            write_now = arguments.get(_FLAG, False)
            preview.update(
                navidrome_write_now=write_now,
                navidrome_unread_moves=[unread],
                navidrome_wait_note="Navidrome loses the plays."
                if write_now
                else "Wait for Navidrome.",
            )
        if operation == "library.tags.batch.preview":
            self._page = {"items": items[:10], "total": len(items)}
            preview.update(items=items[:10], chunk_count=2)
            return {"status": "completed", "result": preview}
        return preview


def _editor(qtbot, service, mode, confirm):
    large = mode == "large"
    dialog = TagEditorDialog(
        () if large else service.tracks,
        lambda: service,
        track_source=(lambda: service.tracks) if large else None,
        track_count=len(service.tracks),
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    if mode == "names":
        dialog.names_button.click()
    else:
        dialog.field.setCurrentIndex(dialog.field.findData("title"))
        dialog.action.setCurrentIndex(dialog.action.findData("clear"))
        dialog.add_action.click()
    return dialog


@pytest.mark.parametrize("mode", ["manual", "names", "large"])
@pytest.mark.parametrize("decision", ["wait", "exclude", "write", "cancel"])
def test_tag_change_matches_the_exact_preview(
    qtbot, tmp_path: Path, monkeypatch, mode: str, decision: str
):
    count = 257 if mode == "large" else 2
    tracks = [(i + 1, tmp_path / f"Artist - Title {i}.mp3") for i in range(count)]
    service = _Service(tracks)
    prompts, confirmations = [], []

    def ask(_parent, paths, total, *, can_exclude=True):
        prompts.append((list(paths), total, can_exclude))
        return decision

    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", ask)
    dialog = _editor(qtbot, service, mode, lambda _, spec: confirmations.append(spec) or True)
    dialog.preview.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    if mode != "manual":
        assert dialog.apply_button.isEnabled()
        dialog.apply_button.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy)
        if decision in {"exclude", "write"}:
            assert not service.writes and not confirmations
            assert dialog.apply_button.isEnabled()
            dialog.apply_button.click()
            qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert prompts == [([str(tracks[-1][1])], count, True)]
    assert _FLAG not in service.previews[0]
    if decision == "cancel":
        assert not service.writes and not confirmations
        return
    fresh = decision in {"exclude", "write"}
    assert len(service.previews) == (2 if fresh else 1)
    original = service.previews[0]
    final = service.previews[-1]
    if decision == "exclude":
        assert final == {**original, "tracks": original["tracks"][:-1]}
        assert f"{count - 1}" in confirmations[0].title
    if decision == "write":
        assert final == {**original, _FLAG: True}
        assert "plays" in confirmations[0].required_acknowledgement
    else:
        assert not confirmations[0].required_acknowledgement
    expected = {"confirmation_id": "preview-2" if fresh else "preview-1"}
    if decision == "write":
        expected[_FLAG] = True
    assert service.writes == [expected]


def test_cancelling_the_loss_confirmation_never_opts_in_next_time(qtbot, tmp_path, monkeypatch):
    service = _Service([(1, tmp_path / "one.mp3")])
    answers = iter(["write", "wait"])
    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", lambda *a, **k: next(answers))
    specs = []
    dialog = _editor(qtbot, service, "manual", lambda _, spec: specs.append(spec) or False)
    for _ in range(2):
        dialog.preview.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert [bool(spec.required_acknowledgement) for spec in specs] == [True, False]
    assert [args.get(_FLAG, False) for args in service.previews] == [False, True, False]
    assert not service.writes
    confirmation = StructuredWriteDialog(specs[0])
    qtbot.addWidget(confirmation)
    confirmation.open()
    check = confirmation.findChild(QCheckBox, "writeRequiredAcknowledgement")
    assert "plays" in check.accessibleName() and not check.isChecked()
    assert not confirmation.panel.confirm_button.isEnabled()
    check.click()
    assert confirmation.panel.confirm_button.isEnabled()


@pytest.mark.parametrize("mismatch", ["unexpected consent", "different song", "missing consent"])
def test_the_server_cannot_change_the_risk_during_a_preview(qtbot, tmp_path, monkeypatch, mismatch):
    service = _Service([(1, tmp_path / "one.mp3"), (2, tmp_path / "two.mp3")])
    original = service.invoke

    def invoke(operation, arguments):
        response = original(operation, arguments)
        if mismatch == "unexpected consent":
            response[_FLAG] = True
        elif arguments.get(_FLAG):
            if mismatch == "different song":
                response["navidrome_unread_moves"] = [str(service.tracks[0][1])]
            else:
                del response[_FLAG]
        return response

    monkeypatch.setattr(service, "invoke", invoke)
    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", lambda *a, **k: "write")
    specs = []
    dialog = _editor(qtbot, service, "manual", lambda _, spec: specs.append(spec) or True)
    dialog.preview.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert "Preview the edit again" in dialog.status.text()
    assert not specs and not service.writes


@pytest.mark.parametrize("decision", ["cancel", "write"])
def test_csv_import_never_trims_or_replaces_the_supplied_rows(
    qtbot, tmp_path, monkeypatch, decision
):
    source = tmp_path / "edits.csv"
    csv = b"Track,Tag\n1,First\n2,Second\n"
    source.write_bytes(csv)
    service = _Service([(1, tmp_path / "one.mp3"), (2, tmp_path / "two.mp3")])
    prompts, specs = [], []

    def ask(_parent, paths, total, *, can_exclude=True):
        prompts.append((total, can_exclude))
        return decision

    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", ask)
    dialog = TagImportDialog(
        source,
        invoke=service.invoke,
        field_labels={"title": "Title"},
        max_rows=50,
        confirm=lambda _, spec: specs.append(spec) or True,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.read_button.click()
    qtbot.waitUntil(lambda: dialog.identity_column.count() == 3)
    dialog.identity_kind.setCurrentIndex(dialog.identity_kind.findData("id"))
    dialog.identity_column.setCurrentIndex(dialog.identity_column.findData("Track"))
    dialog.field_column.setCurrentIndex(dialog.field_column.findData("Tag"))
    dialog.field_name.setCurrentIndex(dialog.field_name.findData("title"))
    dialog.map_button.click()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert prompts == [(2, False)] and source.read_bytes() == csv
    if decision == "cancel":
        assert "smaller CSV" in dialog.status.text()
        assert not service.writes and not specs
        return
    assert service.previews[1] == {**service.previews[0], _FLAG: True}
    assert "plays" in specs[0].required_acknowledgement
    assert service.writes == [{"confirmation_id": "preview-2", _FLAG: True}]
