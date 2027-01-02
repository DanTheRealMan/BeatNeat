"""The chooser can inspect and signal a choice, never apply one."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.cover_facts_support import picture


def album(count: int = 3) -> dict[str, Any]:
    return {
        "key": "a",
        "complete": True,
        "compilation": False,
        "without_picture": [],
        "covers": [
            {
                "sha256": str(i),
                "width": 600,
                "height": 600,
                "bytes": 4200,
                "songs": [
                    {"path": f"{i}-{n}", "title": f"Song {i}", "kept": i == 2}
                    for n in range(2 if i == 0 else 1)
                ],
            }
            for i in range(count)
        ],
    }


def make(qtbot: Any, count: int = 3, **fields: Any) -> Any:
    from beatneat.ui.cover_chooser import CoverChooser

    widget = CoverChooser()
    qtbot.addWidget(widget)
    widget.resize(930, 530)
    widget.set_album(album(count) | fields, {str(i): picture(100, seed=i) for i in range(count)})
    widget.show()
    return widget


def test_choice_kept_and_compare_are_read_only(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from beatneat.ui import cover_chooser

    monkeypatch.setattr(cover_chooser, "looks_enlarged", lambda *_: True)
    path = tmp_path / "3.mp3"
    path.write_bytes(b"unchanged song")
    data = album()
    data["covers"][2]["songs"][0]["path"] = str(path)
    widget = make(qtbot, **data)
    assert widget.choice.sha256 == "0"
    assert widget.target_paths() == ("1-0",)
    widget.grid.setCurrentRow(1)
    widget.compare.click()
    assert widget.comparison.isVisible()
    widget.comparison.close()
    assert widget.target_paths() == ("0-0", "0-1")
    assert widget.choice.sha256 == "1" and "enlarged" not in repr(widget.choice)
    assert path.read_bytes() == b"unchanged song"
    assert str(path) not in widget.target_paths()
    widget.kept_checks[str(path)].click()
    assert str(path) in widget.target_paths()
    widget.grid.setCurrentRow(0)
    assert str(path) not in widget.target_paths()


@pytest.mark.parametrize("count", [0, 1, 3, 40])
def test_all_pictures_but_no_compilation_pick(qtbot: Any, count: int) -> None:
    widget = make(qtbot, count, compilation=True)
    assert widget.grid.count() == count
    assert widget.choice is None and not widget.target_paths()


def test_stopped_failed_and_late(qtbot: Any) -> None:
    from beatneat.ui.cover_chooser import CoverChoice

    widget = make(qtbot)
    widget.show_source("discovered")
    first = widget.begin_search()
    widget.stop()
    widget.finish_search(first, [CoverChoice("discovered", "old")])
    assert not widget.grid.count()
    second = widget.begin_search()
    widget.finish_search(second, [], failed=True)
    assert widget.status.text() and not widget.grid.count()
    third = widget.begin_search()
    widget.finish_search(third, [CoverChoice("discovered", "new")])
    widget.finish_search(second, [CoverChoice("discovered", "late")])
    assert widget.grid.count() == 1 and widget.choices[0].sha256 == "new"


def test_album_strip_groups_the_same_picture_at_two_sizes(tmp_path: Path) -> None:
    from tests.unit.automation.cover_facts_support import track
    from tests.unit.automation.test_v08xk_mixed_covers import MAIN, OTHER, _key, _open, _resized

    from beatneat.application.album_index import album_tracks, read_album_index
    from beatneat.ui.albums_controller import mixed_pictures

    music = tmp_path / "Music"
    for i, data in enumerate([MAIN, _resized(MAIN, 300), OTHER]):
        track(music / f"{i}.mp3", title=f"Song {i}", cover=data)
    service = _open(tmp_path, music)
    try:
        factory = service.session_factory
        pictures = mixed_pictures(
            album_tracks(factory, read_album_index(factory).by_key[_key()].record_ids)
        )
        assert len({item[0] for item in pictures}) == 2
        assert all(item[1] is not None for item in pictures)
    finally:
        service.close()


def test_image_file_pins_original_without_writing(qtbot: Any, tmp_path: Path) -> None:
    import hashlib

    widget = make(qtbot)
    file = tmp_path / "cover.jpg"
    payload = picture(640, seed=42)
    file.write_bytes(payload)
    widget.show_source("file")
    widget.input.setText(str(file))
    widget.action.click()
    qtbot.waitUntil(lambda: not widget._runner.busy, timeout=10000)
    assert widget.grid.count() == 1
    widget.grid.setCurrentRow(0)
    assert widget.choice.sha256 == hashlib.sha256(payload).hexdigest()
    assert widget.choice.width == 640
    assert "2-0" not in widget.target_paths()
    assert file.read_bytes() == payload
    widget.input.selectAll()
    qtbot.keyClicks(widget.input, "other")
    assert widget.choice is None and widget.grid.count() == 0


def test_settings_are_independent_and_emit_only_edits(qtbot: Any) -> None:
    from PySide6.QtWidgets import QSpinBox

    from beatneat.ui.cover_chooser import CoverSettings

    widget = make(qtbot)
    widget.options.click()
    settings = widget.findChild(CoverSettings)
    preferred = settings.findChild(QSpinBox, "reviewed_cover_min_pixels")
    label = settings.findChild(QSpinBox, "albums_small_cover_min_pixels")
    assert preferred.value() == label.value() == 300
    label.setValue(701)
    with qtbot.waitSignal(widget.settings_changed) as signal:
        settings.accept()
    assert signal.args == [{"albums_small_cover_min_pixels": 701}]
    assert widget.settings.reviewed_cover_min_pixels == 300
    assert len(widget.tags(widget.choices[1])) == 1


def test_a_real_read_never_changes_a_song(qtbot: Any, tmp_path: Path) -> None:
    from tests.unit.automation.cover_facts_support import track
    from tests.unit.automation.test_v08xk_mixed_covers import MAIN, OTHER, _key, _open

    from beatneat.ui.cover_chooser import CoverChooser

    music = tmp_path / "Music"
    songs = [music / f"{i}.mp3" for i in range(3)]
    for i, data in enumerate([MAIN, MAIN, OTHER]):
        track(songs[i], title=f"Song {i}", cover=data)
    before = [song.read_bytes() for song in songs]
    service = _open(tmp_path, music)
    try:
        service.record_reviewer_decision(
            songs[2], kind="cover", note="Keep.", cover={"keep_current": True}
        )
        chooser = CoverChooser(service=lambda: service)
        qtbot.addWidget(chooser)
        chooser.show()
        activity = []
        chooser.activity.connect(activity.append)
        chooser.load_album(_key())
        qtbot.waitUntil(lambda: not chooser._runner.busy, timeout=30000)
        assert len(chooser.choices) == 2 and any(activity)
        assert chooser.choice and not chooser.target_paths()
        chooser.grid.setCurrentRow(1)
        chooser.compare.click()
        chooser.comparison.accept()
        assert set(chooser.target_paths()) == set(map(str, songs[:2]))
        assert [song.read_bytes() for song in songs] == before
        assert service.album_covers(key=_key())["covers"][1]["songs"][0]["kept"]
    finally:
        service.close()


def test_late_worker_cannot_overwrite_saved_covers(qtbot: Any) -> None:
    import threading

    from tests.ui.test_v099j_write_cover import Service

    from beatneat.config import UserSettings
    from beatneat.ui.cover_chooser import CoverChooser

    fake = Service()
    fake.hold = threading.Event()
    chooser = CoverChooser(service=lambda: fake, settings=UserSettings(online_lookup_enabled=True))
    qtbot.addWidget(chooser)
    chooser.set_album(album(1) | {"album": "Rain"}, {"0": picture(80, seed=3)})
    chooser.show()
    chooser.show_source("discovered")
    chooser.action.click()
    try:
        qtbot.waitUntil(fake.entered.is_set)
        chooser.stop()
        chooser.show_source("store")
    finally:
        fake.hold.set()
    qtbot.waitUntil(lambda: not chooser._runner.busy, timeout=15000)
    assert len(chooser.choices) == 1 and chooser.choices[0].source == "store"
    chooser.show_source("discovered")
    assert chooser.grid.count() == 0
    chooser.action.click()
    qtbot.waitUntil(lambda: not chooser._runner.busy, timeout=15000)
    assert chooser.grid.count() == 3
    chooser.grid.setCurrentRow(0)
    assert chooser.choice.candidate == fake.found[0]
    assert not fake.reviewed and threading.get_ident() not in fake.threads


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_settings_follow_the_visible_chooser(qtbot: Any, theme: str) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.cover_chooser import CoverChooser, CoverSettings
    from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme(theme))
    widget = CoverChooser(host)
    host.show()
    widget.options.click()
    settings = widget.findChild(CoverSettings)
    assert THEME_TOKENS[theme]["surface"] in settings.styleSheet()
    settings.reject()
