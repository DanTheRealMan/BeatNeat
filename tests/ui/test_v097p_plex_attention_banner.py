"""0.9.7 (part P): the "Plex wasn't updated" banner that never cleared.

The report: Home showed "Plex wasn't updated" for one file. Synchronize now read as a success,
but the banner came back: Plex lists the song under an artist spelled unlike its tags, BeatNeat
leaves that artist (it holds other artists' songs too), so every sync updated nothing, and the
banner and Activity said only "See Activity for details". Now the banner and each Activity row
carry the file's own reason; an artist difference offers Open in Review and Keep Plex's artist
(no Synchronize now that cannot change anything); the status never says verified while the file
still needs you; Keep is remembered across a restart and has an Undo; and a file that syncs
later leaves the banner.

The UAT seed, a temporary database and recorded service calls; nothing reaches Plex.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_v08xo_plex_after_writes import (
    _not_updated,
    _record_plex,
    _seed,
    _window,
)

from beatneat.application.plex_attention import AttentionNote
from beatneat.application.plex_followup import automatic_plex_profile
from beatneat.automation.service import AutomationService
from beatneat.db.plex_followup_repository import (
    PlexAttentionRepository,
    PlexFollowUpRepository,
)
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 60_000


def _mismatch_items(
    path: Path, reason: str = "mixed_container", also: dict[str, list[str]] | None = None
) -> list[dict[str, Any]]:
    return AutomationService._plex_attention_items(
        {
            "items": [
                {
                    "source_path": str(path),
                    "status": "different",
                    "differences": {
                        "album_artist": ["Example Band", "The Example Band"],
                        **(also or {}),
                    },
                    "plex_artist_mismatch": {
                        "expected_album_artist": "Example Band",
                        "plex_artist": "The Example Band",
                        "reason": reason,
                    },
                }
            ]
        }
    )


class _Plex:
    """The automatic sync's execute: Plex keeps its artist until ``fixed`` (a class attribute
    that is not a function, so the service does not bind to it); ``reason`` and ``also`` (other
    tags Plex differs in) shape the artist difference."""

    def __init__(self) -> None:
        self.fixed = False
        self.reason = "mixed_container"
        self.also: dict[str, list[str]] | None = None
        self.executed: list[tuple[Path, ...]] = []

    def __call__(self, paths: list[Path], **_: Any) -> dict[str, Any]:
        self.executed.append(tuple(paths))
        items = [] if self.fixed else _mismatch_items(paths[0], self.reason, self.also)
        return {
            "targeted_scan_count": 0,
            "metadata_update_count": 0,
            "attention_count": len(items),
            "attention_items": items,
            "failed_count": 0,
            "failed_items": [],
        }


def _sync_once(qtbot: Any, window: MainWindow, plex: _Plex, path: Path) -> None:
    before = len(plex.executed)
    window.plex_sync_controller.queue_automatic_plex_sync((path,))
    qtbot.waitUntil(
        lambda: len(plex.executed) > before and window._plex_sync_thread is None,
        timeout=_WAIT_MS,
    )
    qtbot.waitUntil(lambda: not window.plex_sync_controller._checkpoint_writes, timeout=_WAIT_MS)


def _names(window: MainWindow) -> list[str]:
    banner = _not_updated(window)
    assert banner is not None
    return [button.objectName() for button in banner.action_buttons()]


def test_an_artist_plex_keeps_is_one_banner_with_its_reason_and_no_synchronize_now(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-kept")
    _record_plex(monkeypatch)
    plex = _Plex()
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    path = seeded.source_path
    try:
        _sync_once(qtbot, window, plex, path)
        (item,) = _mismatch_items(plex.executed[0][0])
        message = item["message"]

        banner = _not_updated(window)
        assert banner is not None
        assert banner.title() == "Plex wasn't updated"
        assert banner.text() == message
        assert "See Activity" not in banner.text()
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]
        assert banner.findChild(QPushButton, "plexSynchronizeNowButton") is None
        status = window.status_label.text()
        assert "still needs you" in status and "verified" not in status.casefold()
        rows = WorkflowActivityEventStore(session_factory).list_recent(limit=20)
        failed = [row for row in rows if row.event_type == "FAILED"]
        assert [row.message for row in failed] == [message]
        assert "See Activity" not in failed[0].message

        # Another sync changes nothing: the same banner, with the same words and steps.
        _sync_once(qtbot, window, plex, path)
        again = _not_updated(window)
        assert again is not None and again.text() == message
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]
    finally:
        window.close()


def test_keep_plex_artist_persists_survives_a_restart_and_undo_asks_again(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-keep")
    _record_plex(monkeypatch)
    plex = _Plex()
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    path = seeded.source_path
    try:
        _sync_once(qtbot, window, plex, path)
        message = _mismatch_items(plex.executed[0][0])[0]["message"]

        # The banner survives a restart with the same reason and steps.
        window.close()
        window = _window(qtbot, seeded, session_factory)
        qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)
        banner = _not_updated(window)
        assert banner is not None and banner.text() == message
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]

        keep = banner.findChild(QPushButton, "plexKeepArtistButton")
        assert keep is not None and keep.text() == "Keep Plex's artist"
        keep.click()
        assert _not_updated(window) is None
        qtbot.waitUntil(
            lambda: not window.plex_sync_controller._checkpoint_writes, timeout=_WAIT_MS
        )
        profile = automatic_plex_profile(window._user_settings)
        assert profile is not None
        stored = PlexAttentionRepository(session_factory).load(profile)
        assert stored is not None and [entry.plex_artist for entry in stored.kept] == [
            "The Example Band"
        ]
        assert stored.notes == ()
        assert PlexFollowUpRepository(session_factory).load(profile) is None or (
            PlexFollowUpRepository(session_factory).load(profile).failed is None  # type: ignore[union-attr]
        )
        rows = WorkflowActivityEventStore(session_factory).list_recent(limit=5)
        assert "Kept the artist Plex lists" in rows[0].message

        # Kept: after a restart, and after another sync that finds the same artists, no banner.
        window.close()
        window = _window(qtbot, seeded, session_factory)
        qtbot.waitUntil(
            lambda: window.plex_sync_controller._checkpoint_reader is None, timeout=_WAIT_MS
        )
        _sync_once(qtbot, window, plex, path)
        assert _not_updated(window) is None
        assert "verified" in window.status_label.text().casefold()

        # Undo asks again, with the same words.
        window.plex_sync_controller.reopen_plex_artist(path)
        banner = _not_updated(window)
        assert banner is not None and banner.text() == message
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]
        qtbot.waitUntil(
            lambda: not window.plex_sync_controller._checkpoint_writes, timeout=_WAIT_MS
        )
        again = PlexAttentionRepository(session_factory).load(profile)
        assert again is not None and again.kept == ()
    finally:
        window.close()


def test_a_file_that_syncs_later_leaves_the_banner(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-fixed")
    _record_plex(monkeypatch)
    plex = _Plex()
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    try:
        _sync_once(qtbot, window, plex, seeded.source_path)
        assert _not_updated(window) is not None

        # The tags were fixed in Review (or the match in Plex): the next sync passes.
        plex.fixed = True
        _sync_once(qtbot, window, plex, seeded.source_path)

        assert _not_updated(window) is None
        assert window.plex_sync_controller._failed_automatic is None
        assert window.plex_sync_controller._attention_notes == {}
    finally:
        window.close()


def test_open_in_review_selects_the_proposal_or_shows_the_song_in_library(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-review")
    window = _window(qtbot, seeded, session_factory)
    controller = window.plex_sync_controller
    path = seeded.source_path
    shown: list[tuple[Path, ...]] = []
    try:
        monkeypatch.setattr(window.library_page, "show_paths_in_review", shown.append)
        monkeypatch.setattr(
            window.review_queue_controller, "review_paths_in_queue", lambda paths: tuple(paths)
        )
        controller.open_attention_in_review(path)
        assert shown == [(path,)]

        monkeypatch.setattr(
            window.review_queue_controller, "review_paths_in_queue", lambda _paths: ()
        )
        controller.open_attention_in_review(path)
        assert shown == [(path,)]
        assert window.navigation.currentRow() == int(Workspace.LIBRARY)
        assert window.status_label.text() == (
            f"{path.name} has no proposal in Review. Use Edit tags or Research album here to "
            "change its tags."
        )
    finally:
        window.close()


def test_synchronize_now_compares_only_the_files_a_new_comparison_can_change(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-mixed")
    window = _window(qtbot, seeded, session_factory)
    controller = window.plex_sync_controller
    kept_artist = seeded.source_path
    retryable = seeded.media_directory / "Other Song.mp3"
    requeued: list[tuple[Path, ...]] = []
    try:
        qtbot.waitUntil(lambda: controller._checkpoint_reader is None, timeout=_WAIT_MS)
        monkeypatch.setattr(
            controller, "_requeue_automatic", lambda paths, *_args: requeued.append(paths)
        )
        mismatch = _mismatch_items(kept_artist)[0]
        controller._attention_notes = {
            kept_artist: AttentionNote(
                path=kept_artist,
                kind="plex_artist_mismatch",
                message=mismatch["message"],
                steps=("review_tags", "keep_plex_artist"),
                plex_artist="The Example Band",
                expected_album_artist="Example Band",
            ),
            retryable: AttentionNote(
                path=retryable,
                kind="different",
                message="Plex still differs in title for Other Song.mp3. Synchronize it again.",
                steps=("synchronize",),
            ),
        }
        controller._failed_automatic = plex_sync._FailedAutomaticSync(
            (retryable, kept_artist), False, plex_sync._AutomaticExtras()
        )
        controller._show_failed_banner()
        banner = _not_updated(window)
        assert banner is not None
        assert banner.text().startswith("2 files still need you in Plex. Plex lists")
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]

        controller.synchronize_failed_automatic()

        assert requeued == [(retryable,)]
        failed = controller._failed_automatic
        assert failed is not None and failed.paths == (kept_artist,)
        # The retried file's note stays until its result (a reason back in the same words).
        assert set(controller._attention_notes) == {kept_artist, retryable}
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]
        assert _not_updated(window) is not None
        assert _not_updated(window).text() == mismatch["message"]  # type: ignore[union-attr]

        # Nothing left that a comparison can change: Synchronize now compares nothing.
        controller.synchronize_failed_automatic()
        assert requeued == [(retryable,)]
        assert controller._failed_automatic is not None
    finally:
        controller._automatic_timer.stop()
        window.close()


# -- review fixes --------------------------------------------------------------------------------


def _banners(window: MainWindow) -> list[tuple[str, str]]:
    return [(banner.key, banner.title()) for banner in window.banners.area.banners()]


def test_after_keep_a_later_sync_raises_no_banner_until_another_tag_differs(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-kept-later")
    _record_plex(monkeypatch)
    plex = _Plex()
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    path = seeded.source_path
    try:
        _sync_once(qtbot, window, plex, path)
        banner = _not_updated(window)
        assert banner is not None
        keep = banner.findChild(QPushButton, "plexKeepArtistButton")
        assert keep is not None
        keep.click()
        qtbot.waitUntil(
            lambda: not window.plex_sync_controller._checkpoint_writes, timeout=_WAIT_MS
        )
        assert _banners(window) == []

        # The same artist difference again: no banner of any kind, and the status is verified.
        _sync_once(qtbot, window, plex, path)
        assert _banners(window) == []
        assert "verified" in window.status_label.text().casefold()

        # Plex now also differs in the title: that needs you, with Synchronize now.
        plex.also = {"title": ["New Title", "Old Title"]}
        _sync_once(qtbot, window, plex, path)
        later = _not_updated(window)
        assert later is not None
        assert later.text() == (
            f"Plex still differs in title for {path.name} after the update was sent and "
            "checked again. Synchronize it again."
        )
        assert _names(window) == ["plexSynchronizeNowButton"]
        assert [key for key, _title in _banners(window)] == [plex_sync.AUTOMATIC_SYNC_BANNER_KEY]
    finally:
        window.close()


def test_a_retry_back_with_the_same_reason_offers_review_and_keep(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-retry")
    _record_plex(monkeypatch)
    plex = _Plex()
    plex.reason = "unmatch_rejected: HTTP 500"
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    path = seeded.source_path
    try:
        _sync_once(qtbot, window, plex, path)
        assert _names(window) == ["plexSynchronizeNowButton", "plexOpenInReviewButton"]
        message = _not_updated(window).text()  # type: ignore[union-attr]

        before = len(plex.executed)
        banner = _not_updated(window)
        assert banner is not None
        synchronize = banner.findChild(QPushButton, "plexSynchronizeNowButton")
        assert synchronize is not None
        synchronize.click()
        qtbot.waitUntil(
            lambda: len(plex.executed) > before and window._plex_sync_thread is None,
            timeout=_WAIT_MS,
        )
        qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)

        again = _not_updated(window)
        assert again is not None and again.text() == message
        assert _names(window) == ["plexOpenInReviewButton", "plexKeepArtistButton"]
    finally:
        window.close()


def test_unchanged_notes_are_not_written_again(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-artist-unchanged")
    _record_plex(monkeypatch)
    plex = _Plex()
    monkeypatch.setattr(AutomationService, "execute_plex_sync", plex)
    window = _window(qtbot, seeded, session_factory)
    controller = window.plex_sync_controller
    writes: list[str] = []
    real = PlexAttentionRepository.save_followup_notes

    def counted(self: PlexAttentionRepository, profile: str, *args: Any) -> None:
        writes.append(profile)
        real(self, profile, *args)

    monkeypatch.setattr(PlexAttentionRepository, "save_followup_notes", counted)
    try:
        _sync_once(qtbot, window, plex, seeded.source_path)
        assert writes, "the first notes are saved"
        profile = automatic_plex_profile(window._user_settings)
        assert profile is not None
        stored = PlexAttentionRepository(session_factory).load(profile)
        assert stored is not None and len(stored.notes) == 1

        writes.clear()
        controller._save_automatic_checkpoint()
        controller._save_automatic_checkpoint()
        qtbot.waitUntil(lambda: not controller._checkpoint_writes, timeout=_WAIT_MS)
        assert writes == []
        assert PlexAttentionRepository(session_factory).load(profile) == stored
    finally:
        window.close()
