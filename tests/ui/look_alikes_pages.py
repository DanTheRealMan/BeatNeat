"""Fingerprint look-alikes in tests (0.9.10): seed synthetic groups, open the tool, check, mark
copies and remove them, the way a person does it."""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from beatneat.application.duplicate_service import (
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    DuplicateKeepAssessment,
    LookAlikeCoverage,
)
from beatneat.application.look_alikes import CheckedScope, look_alike
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.navigation_map import Workspace

_NOW = datetime(2026, 7, 26, tzinfo=UTC)


def seed_look_alikes(
    factory: SessionFactory,
    groups: Sequence[Sequence[Path]],
    *,
    lengths: Sequence[Sequence[float]] | None = None,
    contents: bytes | None = None,
) -> None:
    """Real (synthetic) files; the paths of one group share a fingerprint. ``lengths`` are the
    lengths read from the files. Without ``contents`` every file holds its own bytes."""

    with factory.begin() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for number, paths in enumerate(groups):
            for place, path in enumerate(paths):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents or f"song {number} copy {place} ".encode() * 40)
                facts = path.stat()
                record = inventory.upsert_discovered_file(
                    path=path,
                    size_bytes=facts.st_size,
                    modified_time_ns=facts.st_mtime_ns,
                    status="ok",
                )
                stored = session.get_one(InventoryRecordModel, record.id)
                stored.duration_seconds = 180.0 if lengths is None else lengths[number][place]
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=f"song-{number}",
                    duration_seconds=180.0,
                    generated_at=_NOW,
                    algorithm_version="2",
                )


def keep_settings(window: Any, **values: Any) -> None:
    """Settings as the Settings page saves them: the window's, and the stored ones that the
    shared removal reads."""

    window._user_settings = window._user_settings.model_copy(update=values)
    with window._session_factory.begin() as session:
        UserSettingsRepository(session).save(window._user_settings)


def open_look_alikes(window: Any) -> LookAlikesPage:
    """The tool as Tools opens it: nothing is checked yet."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_wiring.open_look_alikes()
    page = window.look_alikes_controller.page
    assert isinstance(page, LookAlikesPage)
    return page


def check_look_alikes(window: Any, qtbot: Any = None) -> LookAlikesPage:
    """Open the tool, choose the whole library and press Check."""

    page = open_look_alikes(window)
    page.cards.cards["all"].button.click()
    page.summary.check_button.click()
    if qtbot is not None:
        qtbot.waitUntil(lambda: page.checked and not page.run.kind, timeout=30_000)
    return page


def mark_others(page: LookAlikesPage) -> tuple[Path, ...]:
    """In every group keep the suggested copy (the first one when BeatNeat suggests none) and
    mark the others. The marked copies."""

    for row in page.model.groups():
        if not row.gone:
            page.open_group(row.key)
            suggested = page.group.suggested_button
            if suggested.isEnabled():
                suggested.click()
            else:
                page.keep_only(row.found.members[0].path)
    page.show_list()
    return page.marked_copies()


def look_alikes_page(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> LookAlikesPage:
    """The page alone, after a check that found two groups of three copies."""

    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    engine = create_database(Path(folder.name) / "layout.sqlite3")
    page = LookAlikesPage(
        create_session_factory(engine),
        writing=lambda: False,
        running=lambda: False,
        duration=lambda seconds: f"{seconds:.0f} s",
    )
    qtbot.addWidget(page)
    ends = (engine.dispose, folder.cleanup)
    monkeypatch.setattr(page, "end_of_test", ends, raising=False)
    groups = []
    for number, song in enumerate(("Harbor", "Low Tide")):
        members = tuple(
            DuplicateCandidateMember(
                inventory_record_id=3 * number + place + 1,
                path=Path(folder.name) / shelf / f"{song}.mp3",
                size_bytes=1_000 + place,
                modified_time_ns=1,
                duration_seconds=180.0,
                bitrate=320_000 - place * 64_000,
                title=song,
                artist="Marla Voss",
            )
            for place, shelf in enumerate(("Main", "Phone", "Loose"))
        )
        group = DuplicateCandidateGroup(
            fingerprint_digest=f"{number + 1:064x}",
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=180_000,
            total_members=3,
            members=members,
            members_truncated=False,
            keep_assessments=tuple(
                DuplicateKeepAssessment(member.inventory_record_id, 50, 1, False, True, ("Tie",))
                for member in members
            ),
        )
        groups.append(look_alike(group, UserSettings()))
    page.cards.cards["all"].button.click()
    page.check_started()
    page.show_checked(groups, CheckedScope(datetime.now(UTC), LookAlikeCoverage(6, {})))
    page.show()
    return page


def answer(monkeypatch: pytest.MonkeyPatch, yes: bool = True) -> list[str]:
    """Answer the questions before a write; each question's full words are collected."""

    asked: list[str] = []
    button = QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No

    def question(_parent: object, title: str, text: str, *_rest: object) -> object:
        asked.append(f"{title}\n{text}")
        return button

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def said(page: LookAlikesPage) -> str:
    """The words of the page's result card ("" while it is hidden)."""

    return "" if page.outcome.isHidden() else page.outcome.message_label.text()
