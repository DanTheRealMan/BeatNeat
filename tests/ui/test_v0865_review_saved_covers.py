"""0.8.65: a cover chosen in Review is saved by Approve and embedded by every Apply.

Before, Approve kept the chosen cover in the window's memory only: a reload or a restart lost
it, a Bulk Apply never embedded it, and an approved row whose tags needed no change read "No
Changes" (shown as Up to date). Invented names only.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen import MutagenError
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QListWidget, QMessageBox, QPushButton, QTableView
from tests.ui.test_main_window import _ONE_PIXEL_PNG, _seed_review_candidate

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.saved_covers import keep_picture, save_approved_cover, saved_cover_for
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.reviewer_decision_repository import (
    APPROVED_WITH_KEY,
    EMBEDDED_BY_KEY,
    ReviewerDecisionRepository,
)
from beatneat.domain.library import ScanRoot
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_STATE_COLUMN = 6
_IMAGE = CoverArtImage(
    image_id=77,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)


def _library(tmp_path: Path, names: tuple[str, ...], *, same_tags: bool) -> tuple[Any, list[Path]]:
    """A library of invented songs waiting in Review. ``same_tags``: the file already carries
    the proposal's tags, so only a cover can change."""

    library = tmp_path / "library"
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    songs: list[Path] = []
    for name in names:
        song = library / f"{name}.mp3"
        title = f"Quiet Harbour {name}" if same_tags else f"Old title {name}"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[title]))
        tags.add(TPE1(encoding=3, text=["The Paper Lanterns"]))
        tags.add(TALB(encoding=3, text=["Tidewater"]))
        tags.save(song, v2_version=3)
        song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
        record_id, _candidate = _seed_review_candidate(
            session_factory,
            song,
            title=f"Quiet Harbour {name}",
            artist="The Paper Lanterns",
            album="Tidewater",
            current_album="Tidewater",
            with_run=True,
        )
        with session_factory.begin() as session:
            inventory = session.get(InventoryRecordModel, record_id)
            assert inventory is not None
            inventory.title = title
            inventory.artist = "The Paper Lanterns"
        songs.append(song)
    return session_factory, songs


def _window(
    qtbot: Any, session_factory: Any, tmp_path: Path, *, online: bool = False, **overrides: Any
) -> MainWindow:
    """A window on the invented library. ``online``: online lookups are on (only with a
    stand-in cover service: no test asks a real provider)."""

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            embed_artwork=True,
            online_lookup_enabled=online,
            backup_directory=str(tmp_path / "backups"),
        ),
        **overrides,
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    # A new window opens Review on the rows to decide; these tests look at approved rows too.
    window.review_queue_controller.set_review_state_filter("all")
    return window


def _choose_cover(window: MainWindow, *, loaded: bool = True) -> str:
    """Choose the invented cover for the selected proposal, as the cover gallery does
    (``loaded``: its full picture is already downloaded)."""

    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    chosen = ArtworkCandidate(image=_IMAGE, thumbnail=None)
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=(chosen,), context_id=candidate_id
    )
    window.review_selection.artwork_candidate = chosen
    if loaded:
        window.review_selection.artwork_payload = _picture()
        window.review_selection.artwork_provenance = ArtworkProvenance(
            provider_key=_IMAGE.provider_key,
            provider_name=_IMAGE.provider_name,
            candidate_id=str(_IMAGE.image_id),
            context_id=candidate_id,
            expected_url=_IMAGE.image_url,
            final_url=_IMAGE.image_url,
            payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        )
    window.review_selection_controller.update_review_decision_actions()
    return candidate_id


def _picture() -> ArtworkImageBytes:
    return ArtworkImageBytes(
        url=_IMAGE.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=_IMAGE.image_url,
    )


def _select(window: MainWindow, rows: tuple[int, ...]) -> None:
    queue = window.findChild(QTableView, "reviewQueueTable")
    for position, row in enumerate(rows):
        queue.selectionModel().select(
            queue.model().index(row, 0),
            (
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                if position == 0
                else QItemSelectionModel.SelectionFlag.Select
            )
            | QItemSelectionModel.SelectionFlag.Rows,
        )


def _row_of(window: MainWindow, song: Path) -> int:
    model = window.review_page.review_model
    return next(row for row in range(model.rowCount()) if model.item(row, 0).text() == song.name)


def _state(window: MainWindow, song: Path) -> str:
    return window.review_page.review_model.item(_row_of(window, song), _STATE_COLUMN).text()


def _cover_decisions(session_factory: Any, song: Path) -> list[Any]:
    with session_factory() as session:
        inventory = session.query(InventoryRecordModel).filter_by(path=str(song)).one()
        return [
            decision
            for decision in ReviewerDecisionRepository(session).for_inventory(inventory.id)
            if decision.kind == "cover"
        ]


def _embedded(song: Path) -> bytes | None:
    try:
        pictures = ID3(song).getall("APIC")
    except (OSError, MutagenError):
        return None
    return pictures[0].data if pictures else None


def test_a_cover_only_approval_saves_the_cover_and_reads_cover_only(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=True)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    page = window.review_page
    queue = window.review_queue_controller
    # The tags already match: without a cover Approve only confirms the file as it is.
    assert page.approve_button.text() == "Approve as is"
    assert queue.review_rail_counts()["state:decide"] == 0
    assert queue.review_rail_counts()["state:approved"] == 0
    candidate_id = _choose_cover(window)
    assert page.approve_button.text() == "Approve"
    assert queue.review_rail_counts()["state:decide"] == 1
    page.keep_current_artwork_checkbox.setChecked(True)
    window.review_selection_controller.update_review_decision_actions()
    assert page.approve_button.text() == "Approve as is"
    assert queue.review_rail_counts()["state:decide"] == 0
    page.keep_current_artwork_checkbox.setChecked(False)
    window.review_selection_controller.update_review_decision_actions()
    assert page.approve_button.isEnabled() and page.approve_button.text() == "Approve"
    page.review_table.clearSelection()
    assert queue.review_rail_counts()["state:decide"] == 0
    _select(window, (0,))
    assert _choose_cover(window) == candidate_id
    page.approve_button.click()
    assert queue.review_rail_counts()["state:decide"] == 0
    assert queue.review_rail_counts()["state:approved"] == 1
    assert queue.review_state_counts()["approved"] == 1

    (decision,) = _cover_decisions(session_factory, song)
    assert decision.status == "active"
    assert decision.document[APPROVED_WITH_KEY] == {"candidate_id": candidate_id}
    assert decision.document["cover"] == {
        "image_url": _IMAGE.image_url,
        "sha256": hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        "provider_key": "coverartarchive",
    }
    assert decision.document["picture"]["bytes"] == len(_ONE_PIXEL_PNG)
    # The picture itself is kept, so no later step has to ask its source again.
    stored = window.artwork_apply_controller.saved_cover_store().for_pin(
        hashlib.sha256(_ONE_PIXEL_PNG).hexdigest()
    )
    assert stored is not None and stored.image.data == _ONE_PIXEL_PNG
    # It read "No Changes" (shown as Up to date) while a cover waited for Apply.
    assert _state(window, song) == "Approved · Cover only"
    assert "cover saved" in window.review_page.review_action_status.text()
    assert _embedded(song) is None  # an approval never writes a file


def test_an_album_cover_alone_can_be_approved_on_the_next_matching_song(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, songs = _library(tmp_path, ("one", "two"), same_tags=True)
    window = _window(qtbot, factory, tmp_path)
    _select(window, (_row_of(window, songs[0]),))
    _choose_cover(window)
    window.review_page.approve_button.click()
    restarted = _window(qtbot, factory, tmp_path)
    _select(restarted, (_row_of(restarted, songs[1]),))
    assert restarted.review_selection.artwork_candidate is not None
    assert restarted.review_queue_controller.review_rail_counts()["state:decide"] == 1
    assert not _cover_decisions(factory, songs[1])
    restarted.review_page.approve_button.click()
    assert len(_cover_decisions(factory, songs[1])) == 1
    assert all(_embedded(song) is None for song in songs)


def test_api_accepts_a_cover_when_the_tags_match(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
    from beatneat.application.saved_covers import chosen_cover_document

    factory, (song,) = _library(tmp_path, ("one",), same_tags=True)
    window = _window(qtbot, factory, tmp_path)
    _select(window, (0,))
    service = window._automation_service_for_window()
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _picture())
    result = service.invoke(
        "review.approve",
        {
            "path": str(song),
            "candidate_id": window.review_selection.candidate_id,
            "cover": chosen_cover_document(_IMAGE, _picture()),
        },
    )
    assert result["cover_saved"]
    assert len(_cover_decisions(factory, song)) == 1
    assert _embedded(song) is None


def test_an_approval_of_tags_and_a_cover_reads_approved_cover(qtbot: Any, tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)

    window.findChild(QPushButton, "approveProposalButton").click()

    assert _state(window, song) == "Approved · Cover"
    assert len(_cover_decisions(session_factory, song)) == 1


def test_an_approval_without_a_cover_keeps_its_plain_state(qtbot: Any, tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))

    window.findChild(QPushButton, "approveProposalButton").click()

    assert _state(window, song) == "Approved"
    assert _cover_decisions(session_factory, song) == []


def test_the_saved_cover_is_shown_again_after_a_restart(qtbot: Any, tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    candidate_id = _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()

    restarted = _window(qtbot, session_factory, tmp_path)
    assert _state(restarted, song) == "Approved · Cover"
    _select(restarted, (0,))

    selection = restarted.review_selection
    assert selection.candidate_id == candidate_id
    assert selection.artwork_candidate is not None
    assert selection.artwork_candidate.image.image_url == _IMAGE.image_url
    assert selection.artwork_payload is not None
    assert selection.artwork_payload.data == _ONE_PIXEL_PNG
    assert selection.artwork_provenance is not None
    assert selection.artwork_provenance.context_id == candidate_id
    page = restarted.review_page
    assert page.proposed_cover_art_preview.property("approvalState") == "approved"
    assert "saved with the approval" in page.cover_art_metadata_status.text()
    # Apply would embed it: the proposal's summary and the Apply both read the same choice.
    assert restarted.review_apply_controller.selected_cover_in_apply()


def test_one_apply_after_a_restart_embeds_the_saved_cover_and_settles_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )

    previews: list[WriteConfirmationSpec] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        previews.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    restarted = _window(qtbot, session_factory, tmp_path)
    _select(restarted, (0,))
    restarted.findChild(QPushButton, "applySelectedChangesButton").click()

    qtbot.waitUntil(
        lambda: (
            _embedded(song) == _ONE_PIXEL_PNG
            and restarted._file_mutation_thread is None
            and restarted._artwork_mutation_thread is None
        ),
        timeout=60_000,
    )
    assert str(ID3(song).get("TIT2")) == "Quiet Harbour one"
    rows = [row for row in previews[0].rows if row.kind == "covers"]
    assert all(row.before is None for row in rows)
    assert [(row.track, row.file) for row in rows] == [
        ("Quiet Harbour one · The Paper Lanterns", str(song))
    ]
    assert rows[0].after and "1 x 1 px" in rows[0].after and "kB" in rows[0].after
    assert "Cover Art Archive" in rows[0].after
    decisions = _cover_decisions(session_factory, song)
    assert [decision.status for decision in decisions] == ["superseded", "superseded", "active"]
    restarted.review_queue_controller.set_review_state_filter("applied")
    _select(restarted, (0,))
    page = restarted.review_page
    assert not page.review_skip_button.isEnabled()
    assert "Applied" in page.review_model.item(0, 8).text()
    assert "No changes" not in page.review_proposal_summary.text()
    focused: list[str] = []
    monkeypatch.setattr(restarted.activity_controller, "focus_operation", focused.append)
    assert not page.review_written_button.isHidden()
    page.review_written_button.click()
    assert focused == [restarted._last_file_receipt.operation_id]
    assert restarted._last_file_receipt is not None
    assert (
        decisions[1].document[APPROVED_WITH_KEY]["apply_operation_id"]
        == restarted._last_file_receipt.operation_id
    )
    assert APPROVED_WITH_KEY not in decisions[-1].document
    assert decisions[-1].document[EMBEDDED_BY_KEY]["operation_id"]
    with session_factory() as session:
        assert saved_cover_for(session, song) is None  # it no longer waits for an Apply


@pytest.mark.parametrize("replace_after_preview", [False, True], ids=["unchanged", "cover-changed"])
def test_a_bulk_apply_embeds_each_saved_cover_through_the_artwork_transaction(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replace_after_preview: bool
) -> None:
    # "two" changes no tag: its approval is a cover alone.
    session_factory, songs = _library(tmp_path, ("one", "two", "three"), same_tags=False)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window = _window(qtbot, session_factory, tmp_path)
    for song in songs[:2]:
        _select(window, (_row_of(window, song),))
        _choose_cover(window)
        window.findChild(QPushButton, "approveProposalButton").click()
    _select(window, (_row_of(window, songs[2]),))
    # The album's third song is offered the saved cover; the reviewer keeps its own (none).
    assert window.review_selection.artwork_candidate is not None
    window.review_page.keep_current_artwork_checkbox.setChecked(True)
    window.findChild(QPushButton, "approveProposalButton").click()
    assert [_state(window, song) for song in songs] == [
        "Approved · Cover",
        "Approved · Cover",
        "Approved",
    ]

    previews: list[WriteConfirmationSpec] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        previews.append(spec)
        if replace_after_preview:
            replacement = tmp_path / "replacement.png"
            image = QImage(2, 2, QImage.Format.Format_RGB32)
            image.fill(0xFF223344)
            assert image.save(str(replacement))
            candidate = replace(_IMAGE, image_id=78, image_url=_IMAGE.image_url + "-other")
            payload = ArtworkImageBytes(
                candidate.image_url, "image/png", replacement.read_bytes(), 2, 2
            )
            keep_picture(window.artwork_apply_controller.saved_cover_store(), candidate, payload)
            with session_factory.begin() as session:
                prior = saved_cover_for(session, songs[0])
                assert prior is not None
                save_approved_cover(
                    session,
                    path=songs[0],
                    candidate_id=prior.candidate_id,
                    image=candidate,
                    payload=payload,
                )
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    announcements: list[str] = []
    monkeypatch.setattr(
        window.shell, "announce", lambda title, *_args, **_kw: announcements.append(title)
    )
    _select(window, tuple(_row_of(window, song) for song in songs))
    window.findChild(QPushButton, "applySelectedChangesButton").click()

    qtbot.waitUntil(
        lambda: (
            _embedded(songs[1]) == _ONE_PIXEL_PNG
            and window._file_mutation_thread is None
            and window._artwork_mutation_thread is None
            and not window.artwork_apply_controller._saved_cover_paths
        ),
        timeout=60_000,
    )
    assert [str(ID3(song).get("TIT2")) for song in songs] == [
        "Quiet Harbour one",
        "Quiet Harbour two",
        "Quiet Harbour three",
    ]
    assert _embedded(songs[2]) is None  # the offered cover was declined for it
    assert "2 covers to embed" in previews[0].summary
    assert not any(message.startswith("Wrote") for message in announcements)
    assert previews[0].title == "Write 3 files"
    rows = [row for row in previews[0].rows if row.kind == "covers"]
    assert all(row.before is None and Path(row.file).name in row.track for row in rows)
    assert {row.file for row in rows} == {str(song) for song in songs[:2]}
    assert all(row.after and "1 x 1 px" in row.after and "kB" in row.after for row in rows)
    for index, song in enumerate(songs[:2]):
        last = _cover_decisions(session_factory, song)[-1]
        assert last.status == "active"
        if replace_after_preview and index == 0:
            assert _embedded(song) is None
            assert last.document[APPROVED_WITH_KEY]
            assert EMBEDDED_BY_KEY not in last.document
        else:
            assert _embedded(song) == _ONE_PIXEL_PNG
            assert EMBEDDED_BY_KEY in last.document
    # Each embed is its own artwork transaction, with its backup and Undo in History.
    window.history_controller.reload_all_history()
    history = window.findChild(QTableView, "artworkTransactionHistoryTable")
    assert history is not None and history.model().rowCount() >= (1 if replace_after_preview else 2)


def test_undoing_the_approval_withdraws_the_saved_cover(qtbot: Any, tmp_path: Path) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()
    assert _state(window, song) == "Approved · Cover"

    _select(window, (0,))
    window.review_queue_controller.withdraw_selected_approval()

    (decision,) = _cover_decisions(session_factory, song)
    assert decision.status == "revoked"
    assert _state(window, song).startswith("Ready")
    with session_factory() as session:
        assert saved_cover_for(session, song) is None


def test_after_a_restart_the_saved_cover_is_offered_to_another_song_of_the_album(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, songs = _library(tmp_path, ("one", "two"), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (_row_of(window, songs[0]),))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()

    restarted = _window(qtbot, session_factory, tmp_path)
    _select(restarted, (_row_of(restarted, songs[1]),))

    # Offered as a proposal: shown and included, and nothing is saved until it is approved.
    selection = restarted.review_selection
    assert selection.artwork_candidate is not None
    assert selection.artwork_payload is not None
    assert selection.artwork_payload.data == _ONE_PIXEL_PNG
    assert selection.artwork_provenance is not None
    assert selection.artwork_provenance.context_id == selection.candidate_id
    page = restarted.review_page
    assert page.proposed_cover_art_preview.property("approvalState") == "pending"
    assert "approved on one.mp3" in page.cover_art_metadata_status.text()
    assert _cover_decisions(session_factory, songs[1]) == []
    assert _state(restarted, songs[1]).startswith("Ready")

    restarted.findChild(QPushButton, "approveProposalButton").click()

    (decision,) = _cover_decisions(session_factory, songs[1])
    assert decision.document[APPROVED_WITH_KEY] == {"candidate_id": selection.candidate_id}
    assert _state(restarted, songs[1]) == "Approved · Cover"


def test_the_approval_downloads_a_cover_whose_full_picture_was_not_loaded(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)

    class _Covers:
        def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
            return _picture()

    window = _window(
        qtbot,
        session_factory,
        tmp_path,
        online=True,
        artwork_service_factory=lambda _settings: _Covers(),
    )
    _select(window, (0,))
    _choose_cover(window, loaded=False)

    window.findChild(QPushButton, "approveProposalButton").click()

    # 0.8.65 review: the tags are approved at once; the picture is saved when it arrives.
    qtbot.waitUntil(lambda: bool(_cover_decisions(session_factory, song)), timeout=10_000)
    (decision,) = _cover_decisions(session_factory, song)
    assert decision.document["cover"]["sha256"] == hashlib.sha256(_ONE_PIXEL_PNG).hexdigest()
    assert _state(window, song) == "Approved · Cover"
    assert window.review_selection.artwork_payload is not None


def test_a_cover_that_cannot_be_downloaded_is_not_saved_and_the_approval_says_so(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)

    class _NoAnswer:
        def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
            raise OSError("the cover source did not answer")

    window = _window(
        qtbot,
        session_factory,
        tmp_path,
        online=True,
        artwork_service_factory=lambda _settings: _NoAnswer(),
    )
    _select(window, (0,))
    _choose_cover(window, loaded=False)

    window.findChild(QPushButton, "approveProposalButton").click()

    # 0.8.65 review: the tags are approved at once; the download's outcome follows.
    status = window.review_page.review_action_status
    qtbot.waitUntil(lambda: "could not be downloaded" in status.text(), timeout=10_000)
    assert "not saved" in status.text()
    assert _cover_decisions(session_factory, song) == []
    assert _state(window, song) == "Approved"  # the tags are approved; no cover waits


def test_approving_again_with_keep_current_artwork_withdraws_the_saved_cover(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()

    window.review_page.keep_current_artwork_checkbox.setChecked(True)
    window.review_approvals_controller.approve_selected_candidates(refresh_models=True)

    (decision,) = _cover_decisions(session_factory, song)
    assert decision.status == "revoked"
    assert _state(window, song) == "Approved"
