"""0.9.10: the desktop's Review shows the artist an approval writes, and approves only that.

The list and the details name the artist in your own spelling, the Approve all question gives one
example, and a track whose artist you spell another way in between stays in Review with the
reason. Bulk Apply leaves such an older approval out and says why. Synthetic library only.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtWidgets import QMessageBox
from tests.naming_fixtures import named_library
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0858_review_workbench import _window

from beatneat.config import AppPaths, UserSettings
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.identification import CandidateProposal
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import WriteConfirmationSpec

RESEARCHED = "Neon Atlas"
LISTED = "Atlas of Neon"
PICK = "NEON Atlas"
PAIR = {"artist_name_preferred_spellings": f"{RESEARCHED} = {LISTED}"}


def _songs(tmp_path: Path, artists: tuple[str, ...]) -> tuple[SessionFactory, dict[Path, str]]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = {}
    for number, artist in enumerate(artists, 1):
        path = tmp_path / f"song-{number}.mp3"
        # 0.8.60: only a registered proposal provider's proposal is approved with others.
        songs[path] = _seed_review_candidate(
            factory,
            path,
            title=f"Song {number}",
            artist=artist,
            album="First Album",
            provider="acoustid+musicbrainz",
        )[1]
    return factory, songs


def _propose(factory: SessionFactory, path: Path, artist: str) -> None:
    with factory.begin() as session:
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="acoustid+musicbrainz",
                    provider_recording_id="12345678-1234-4234-9234-1234567890ab",
                    provider_release_id=None,
                    title=str(ID3(path)["TIT2"]),
                    artist=artist,
                    album="First Album",
                    album_artist=artist,
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.95,
                    rank=1,
                    query_summary="Synthetic proposal.",
                    retrieved_at=datetime.now(UTC),
                ),
            ),
        )


def _pick(factory: SessionFactory, name: str) -> None:
    ArtistNameAuthorityStore(factory).set_override(artist_spelling_key(name), name)


def _approved(factory: SessionFactory, songs: dict[Path, str]) -> dict[str, str]:
    with factory() as session:
        found = IdentificationReviewRepository(session).get_approved_decisions(
            [ReviewDecisionTarget(path, candidate) for path, candidate in songs.items()]
        )
    names = {candidate: path.name for path, candidate in songs.items()}
    return {names[candidate]: record.proposed_artist for candidate, record in found.items()}


def test_approve_all_asks_with_the_shown_spelling_and_records_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    factory, songs = _songs(tmp_path, (RESEARCHED, RESEARCHED, "Quiet Fox"))
    _pick(factory, PICK)
    window = _window(qtbot, factory)
    assert sorted(item.proposed_artist for item in window._review_items) == [
        PICK,
        PICK,
        "Quiet Fox",
    ]
    path = next(iter(songs))
    assert window.review_queue_controller.select_review_path(path)
    assert window.review_page.proposed_artist_value.text() == PICK
    asked: list[str] = []

    def confirm(_parent: object, _title: str, text: str, *_args: object) -> Any:
        asked.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    window.review_approvals_controller.approve_all_proposals()
    qtbot.waitUntil(lambda: len(_approved(factory, songs)) == 3, timeout=10_000)
    assert f"Review shows “{PICK}” for 2 songs." in asked[0]
    assert _approved(factory, songs) == {
        "song-1.mp3": PICK,
        "song-2.mp3": PICK,
        "song-3.mp3": "Quiet Fox",
    }


@pytest.mark.parametrize("way", ["approve all", "selected", "approve and apply"])
def test_a_pick_made_after_the_rows_were_shown_leaves_them_in_review(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, way: str
) -> None:
    factory, songs = _songs(tmp_path, (RESEARCHED, "Quiet Fox", "Quiet Fox"))
    window = _window(qtbot, factory)
    page = window.review_page
    approvals = window.review_approvals_controller
    if way == "approve all":

        def confirm(*_args: object) -> Any:
            _pick(factory, PICK)
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", confirm)
        approvals.approve_all_proposals()
        shown = window.status_label.text
    else:
        page.review_table.selectAll()
        _pick(factory, PICK)
        shown = page.review_action_status.text
        if way == "selected":
            window.approve_selected_candidate()
        else:
            applied: list[tuple[tuple[Path, ...], Any]] = []
            monkeypatch.setattr(
                window.review_apply_controller,
                "start_bulk_apply",
                lambda paths, **options: applied.append((paths, options["not_approved"])),
            )
            approvals.approve_and_apply_selected()
    qtbot.waitUntil(lambda: "left out 1 track (song-1.mp3)" in shown(), timeout=10_000)
    assert f'Review showed "{RESEARCHED}"' in shown() and f'would write "{PICK}"' in shown()
    assert "Approved 2 proposals" in shown()
    assert _approved(factory, songs) == {"song-2.mp3": "Quiet Fox", "song-3.mp3": "Quiet Fox"}
    if way == "approve and apply":
        # The approved songs go on to Apply, with the name and reason of the one that stays.
        qtbot.waitUntil(lambda: bool(applied), timeout=10_000)
        ((paths, left),) = applied
        assert sorted(paths) == list(songs)[1:]
        assert [path for path, _why in left] == list(songs)[:1] and PICK in left[0][1]
    # Review shows the new spelling, and approving it now records that.
    qtbot.waitUntil(
        lambda: (
            {(row.review_state, row.proposed_artist) for row in window._review_items}
            == {("required", PICK), ("approved", "Quiet Fox")}
        ),
        timeout=10_000,
    )


@pytest.mark.parametrize("queued", [False, True])
def test_approve_and_apply_writes_nothing_when_every_track_is_left_out(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, queued: bool
) -> None:
    factory, songs = _songs(tmp_path, (RESEARCHED, RESEARCHED))
    window = _window(qtbot, factory)
    window.review_page.review_table.selectAll()
    _pick(factory, PICK)
    started: list[object] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "apply_review_selection",
        lambda **options: started.append(options),
    )
    if queued:
        monkeypatch.setattr(
            window.review_apply_controller, "_review_action_busy", lambda *_args: True
        )
    window.review_approvals_controller.approve_and_apply_selected()
    said = "Left out: 2 tracks (" if queued else "left out 2 tracks ("
    qtbot.waitUntil(lambda: said in window.review_page.review_action_status.text(), timeout=10_000)
    qtbot.wait(50)
    assert not window.review_apply_controller.has_queued_review_actions()
    assert started == [] and _approved(factory, songs) == {}
    assert {row.proposed_artist for row in window._review_items} == {PICK}
    assert window._pending_review_continuation is None


@pytest.mark.parametrize(
    ("way", "approved", "asks"),
    [
        ("at once", 1, True),
        ("at once", 2, True),
        ("at once", 2, False),
        ("queued", 1, False),
        ("queued", 2, True),
        ("desktop", 1, False),
        ("desktop", 2, True),
    ],
)
def test_approve_and_apply_writes_the_approved_songs_and_names_the_one_left_out(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    way: str,
    approved: int,
    asks: bool,
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        songs = library.album("Neon", approved + 1)
        for number, song in enumerate(songs):
            _propose(library.service.session_factory, song, "Quiet Fox" if number else RESEARCHED)
    before = [song.read_bytes() for song in songs]
    window = MainWindow(
        create_session_factory(create_database(AppPaths.from_base(tmp_path / "app").database_path)),
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=not asks,
            path_update_mode="keep_current",
        ),
        # The desktop application records approvals and reads Review's rows in the background.
        defer_startup_work=way == "desktop",
    )
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(
        lambda: window.review_page.review_model.rowCount() == len(songs), timeout=10_000
    )
    shown: list[WriteConfirmationSpec] = []
    said: list[str] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        shown.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(
        window.shell, "announce", lambda title, detail="", **_options: said.append(detail)
    )
    busy = [way == "queued"]
    if way == "queued":
        monkeypatch.setattr(
            window.review_apply_controller, "_review_action_busy", lambda *_args: busy[0]
        )
    window.review_page.review_table.selectAll()
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending)
    _pick(window._session_factory, PICK)
    window.review_approvals_controller.approve_and_apply_selected()
    if way == "queued":
        entries = window.review_apply_controller._queued_review_actions
        qtbot.waitUntil(lambda: entries[0].confirmed is not None, timeout=60_000)
        assert [song.read_bytes() for song in songs] == before
        busy[0] = False
    qtbot.waitUntil(lambda: bool(said), timeout=60_000)

    line = "Left out: 1 track (01 old.mp3): Review showed"
    assert len(shown) == int(asks)
    for spec in shown:
        assert [line in problem for problem in spec.problems].count(True) == 1
    assert asks or line in said[0]
    assert songs[0].read_bytes() == before[0]
    assert [str(ID3(song)["TPE1"]) for song in songs[1:]] == ["Quiet Fox"] * approved
    qtbot.waitUntil(
        lambda: (
            {(row.review_state, row.proposed_artist) for row in window._review_items}
            >= {("required", PICK)}
        ),
        timeout=10_000,
    )


def test_bulk_apply_leaves_out_an_approval_with_another_spelling_than_your_pick(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    factory, songs = _songs(tmp_path, (RESEARCHED, "Quiet Fox", "Quiet Fox"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(**PAIR))
    window = _window(qtbot, factory, review_start_state="all", **PAIR)
    window.review_page.review_table.selectAll()
    window.approve_selected_candidate()
    qtbot.waitUntil(lambda: len(_approved(factory, songs)) == 3, timeout=10_000)
    assert _approved(factory, songs)["song-1.mp3"] == LISTED
    _pick(factory, RESEARCHED)

    planned: list[tuple[Path, ...]] = []
    left_out: list[tuple[Path, str]] = []

    class Stopped(Exception):
        """The batch is known: nothing is planned or written in this test."""

    def plan(_factory: object, _service: object, paths: tuple[Path, ...]) -> Any:
        planned.append(paths)
        raise Stopped

    def preflight(prepare: Callable[[], object], **_options: object) -> None:
        # The closure Bulk Apply starts with, asked for its answer and then run itself.
        cells = dict(zip(prepare.__code__.co_freevars, prepare.__closure__ or (), strict=True))
        left_out.extend(cells["renew_authority"].cell_contents()[1])
        with contextlib.suppress(Stopped):
            prepare()

    monkeypatch.setattr(review_apply_controller, "plan_repairs", plan)
    monkeypatch.setattr(window.review_apply_controller, "_start_file_preflight", preflight)
    first, *others = songs
    window.review_apply_controller.start_bulk_apply(tuple(songs), scope="selected")

    assert planned == [tuple(others)]
    assert left_out == [
        (
            first,
            f'This approval says "{LISTED}", but you picked "{RESEARCHED}" for this artist in '
            "Artist names. Undo the approval, then approve the track again.",
        )
    ]
