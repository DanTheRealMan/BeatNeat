"""The album on the screen is the only authority for a cover decision."""

from copy import deepcopy
from hashlib import sha256

import pytest
from tests.ui.test_v0858_review_workbench import _window
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v08xk_mixed_covers import MAIN, OTHER, _key, _open


@pytest.fixture
def collection(tmp_path):
    music = tmp_path / "Music"
    paths = [
        track(
            music / f"{i}.mp3",
            title=f"Song {i}",
            cover=art,
            album="Elsewhere" if i == 4 else "Glasshouse",
        )
        for i, art in enumerate((MAIN, MAIN, OTHER, OTHER, OTHER))
    ]
    service = _open(tmp_path, music)
    try:
        service.record_reviewer_decision(
            paths[3], kind="cover", note="Keep.", cover={"keep_current": True}
        )
        yield service, paths
    finally:
        service.close()


@pytest.mark.parametrize("count", [0, 1, 3, 40])
def test_no_silent_compilation_choice_or_partial_decision(qtbot, count):
    from tests.ui.test_v0913_cover_chooser import album

    from beatneat.config import UserSettings
    from beatneat.ui.review_album_covers import AlbumCoverView

    view = AlbumCoverView(None, service=lambda: None, settings=UserSettings())
    qtbot.addWidget(view)
    doc = album(count) | {"compilation": True, "album": "Sampler", "tracks": count + 1}
    for group in doc["covers"]:
        for song in group["songs"]:
            song["reviewed"] = False
    if count == 0:
        doc["without_picture"] = [
            {"path": "song", "status": "no_picture", "kept": False, "reviewed": False}
        ]
    pics = {str(i): MAIN for i in range(count)}
    view.display(doc | {"tracks": 300_000}, pics)
    assert not view.keep.isEnabled() and not view.use.isEnabled()
    view.display(doc, pics)
    assert view.chooser.grid.count() == count
    assert not view.use.isEnabled() and view.chooser.choice is None
    assert view.songs.topLevelItemCount() == max(1, count)
    view.display(doc | {"complete": False}, pics)
    if count:
        view.chooser.grid.setCurrentRow(0)
    assert not view.use.isEnabled() and not view.keep.isEnabled()


def test_browsing_does_not_decide_or_write(qtbot, collection):
    from beatneat.ui.review_album_covers import AlbumCoverView

    service, paths = collection
    before = [p.read_bytes() for p in paths]
    album = service.album_covers(key=_key())
    view = AlbumCoverView(None, service=lambda: service, settings=service._settings())
    qtbot.addWidget(view)
    view.show()
    view.display(album, {sha256(data).hexdigest(): data for data in (MAIN, OTHER)})
    view.chooser.grid.setCurrentRow(1)
    view.chooser.grid.setCurrentRow(0)
    assert str(paths[3]) not in view.chooser.target_paths()
    assert not view.chooser.kept_checks[str(paths[3])].isChecked()
    assert service.album_covers(key=_key()) == album
    assert [p.read_bytes() for p in paths] == before
    old = view.chooser.choices
    view.chooser.show_source("discovered")
    token = view.chooser.begin_search()
    view.display(
        service.album_covers(key=_key(album="Elsewhere")), {sha256(OTHER).hexdigest(): OTHER}
    )
    view.chooser.finish_search(token, old)
    assert view.title.text() == "Elsewhere"
    assert view.songs.topLevelItemCount() == len(view.chooser.choices) == 1
    assert view.chooser.choices[0].songs[0]["path"] == str(paths[4])


@pytest.mark.parametrize("attack", ["outside", "kept", "new_keep", "donor", "wrong_album"])
def test_stale_or_extra_targets_never_get_a_decision(collection, attack):
    from beatneat.automation.review_album_covers import save_album_choice
    from beatneat.ui.cover_chooser import CoverChoice

    service, paths = collection
    album = deepcopy(service.album_covers(key=_key()))
    digest = sha256(MAIN).hexdigest()
    target = paths[2]
    donor = paths[0]
    if attack == "outside":
        target = paths[4]
    if attack == "kept":
        target = paths[3]
    if attack == "new_keep":
        service.record_reviewer_decision(
            target, kind="cover", note="Keep.", cover={"keep_current": True}
        )
    if attack == "donor":
        donor = paths[2]
    if attack == "wrong_album":
        album["key"] = _key(album="Elsewhere")
    before = service.album_covers(key=_key())
    choice = CoverChoice("album", digest, path=str(donor))
    with pytest.raises(ValueError):
        save_album_choice(service, album, choice, (str(target),), ())
    assert service.album_covers(key=_key()) == before
    assert not service.album_covers(key=_key(album="Elsewhere"))["covers"][0]["songs"][0][
        "reviewed"
    ]


def test_original_store_pin_and_keep_leave_media_untouched(collection):
    from beatneat.automation.review_album_covers import save_album_choice
    from beatneat.ui.cover_chooser import CoverChoice

    service, paths = collection
    before = [p.read_bytes() for p in paths]
    album = service.album_covers(key=_key())
    digest = sha256(MAIN).hexdigest()
    choice = CoverChoice("album", digest, path=album["covers"][0]["source_path"])
    save_album_choice(service, album, choice, (str(paths[2]),), ())
    assert service._reviewed_cover_store().for_pin(digest).image.data == MAIN
    current = service.album_covers(key=_key())
    songs = {s["path"]: s for c in current["covers"] for s in c["songs"]}
    assert songs[str(paths[2])]["reviewed"] and songs[str(paths[3])]["kept"]
    save_album_choice(service, current, None, tuple(map(str, paths[:2])), ())
    assert all(s["kept"] for s in service.album_covers(key=_key())["covers"][0]["songs"])
    assert [p.read_bytes() for p in paths] == before


def test_review_actions_stay_in_place(qtbot, collection):
    from sqlalchemy import update
    from tests.ui.test_main_window import _seed_review_candidate

    from beatneat.application.album_index import clear_album_caches
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.review_repository import IdentificationReviewRepository

    service, paths = collection
    factory = service.session_factory
    _, candidate = _seed_review_candidate(
        factory,
        paths[0],
        title="First",
        album="Glasshouse",
        current_album="Glasshouse",
        with_run=True,
    )
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(paths[0]))
            .values(artist="Juniper Vale", album_artist="Juniper Vale", artwork_count=1)
        )
    clear_album_caches()
    window = _window(qtbot, factory, review_start_state="all")
    page = window.review_page
    actions = (page.approve_button, page.reject_button, page.review_skip_button)
    before = [(b.parentWidget(), b.shortcut(), b.toolTip()) for b in actions]
    assert page.album_covers_link.focusPolicy()
    qtbot.waitUntil(lambda: page.review_model.rowCount() == 1, timeout=15000)
    page.review_table.selectRow(0)
    qtbot.waitUntil(page.album_covers_link.isVisible, timeout=15000)
    before_files = [p.read_bytes() for p in paths]
    page.album_covers_link.click()
    view = page.albums.view
    qtbot.waitUntil(lambda: bool(view.album), timeout=15000)
    assert view.title.text() == "Glasshouse"
    assert view.chooser.height() > window.review_workspace.height() // 2
    assert not window.review_keyboard.trigger("approve")
    view.chooser.grid.setCurrentRow(1)
    assert view.use.isEnabled()
    assert set(view.chooser.target_paths()) == set(map(str, paths[:2]))
    view.use.click()
    qtbot.waitUntil(lambda: not page.albums._save.busy, timeout=15000)
    assert not page.albums.active, view.note.text()
    with factory() as session:
        assert (
            IdentificationReviewRepository(session).get_approved_decision(paths[0], candidate)
            is None
        )
    assert all(s["reviewed"] for s in service.album_covers(key=_key())["covers"][0]["songs"])
    assert before_files == [p.read_bytes() for p in paths]
    qtbot.waitUntil(lambda: page.review_model.rowCount() == 1)
    assert window.review_keyboard.enabled
    assert before == [(b.parentWidget(), b.shortcut(), b.toolTip()) for b in actions]
    assert actions[0].x() < actions[1].x() < actions[2].x()
