"""0.8.19: Cover ties in the Albums view.

A Mixed covers album whose most common pictures tie: the details panel offers Choose the album's
main cover…; the one write confirmation shows the tied pictures side by side, large, each with its
size, track count and folders, none preselected; picking one lists the tracks it would be written
to (a reviewed, kept, waiting or stand-in cover unchecked) and picking another recomputes them;
the amber button counts only the albums that have a cover and stays disabled until a track is
checked; an unpicked tied album is skipped and named as skipped. A synthetic library in temporary
folders only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QWidget
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui.albums_controller import AlbumsController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.mixed_covers_flow import MixedCoversFlow, mixed_covers_spec
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import (
    CoverDecision,
    WriteConfirmationPanel,
    WriteConfirmationSpec,
)

RED = picture(600, seed=1)
BLUE = picture(500, seed=7)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    """Glasshouse: two tracks carry red, two blue (a tie); Lantern: a tie too."""

    music = tmp_path / "Music"
    for number, cover in enumerate((RED, RED, BLUE, BLUE), start=1):
        track(music / "Glasshouse" / f"0{number}.mp3", title=f"Song {number}", cover=cover)
    for number, cover in enumerate((RED, BLUE), start=1):
        track(
            music / "Lantern" / f"0{number}.mp3",
            title=f"Lamp {number}",
            album="Lantern",
            cover=cover,
        )
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    backups = tmp_path / "backups"
    backups.mkdir()
    service.update_settings({"embed_artwork": True, "backup_directory": str(backups)})
    service.add_root(music)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    try:
        yield service, music
    finally:
        service.close()
        album_index.clear_album_caches()


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else bytes(cover.data)


def _open_albums(qtbot: Any, window: MainWindow) -> AlbumsController:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.albums_view_button.click()
    controller = window.albums_controller
    qtbot.waitUntil(
        lambda: controller.index is not None and controller.facts.loaded and not controller.reading,
        timeout=20_000,
    )
    controller.set_filter("all")
    return controller


def _key(album: str = "glasshouse") -> str:
    return f"juniper vale\x1f{album}"


def _tie_preview() -> dict[str, Any]:
    """A preview with one offered album and one three-way tie (one tied picture is small)."""

    def candidate(sha: str, side: int, source: str, odd: list[dict[str, Any]], **extra: Any):  # type: ignore[no-untyped-def]
        return {
            "choice": sha,
            "sha256": sha,
            "width": side,
            "height": side,
            "bytes": 80_000,
            "tracks": 2,
            "renditions": 1,
            "folders": [r"M:\Music\Main Library\Juniper Vale\Northern Line"],
            "source_path": rf"M:\Music\Main Library\Juniper Vale\Northern Line\{source}",
            "odd_tracks": odd,
            "skipped": None,
            "why": "",
            **extra,
        }

    def odd(record: int, title: str, protection: str | None = None) -> dict[str, Any]:
        return {
            "record_id": record,
            "path": rf"M:\Music\Main Library\Juniper Vale\Northern Line\{record:02d}.mp3",
            "title": title,
            "picture": {"width": 500, "height": 500},
            "protection": protection,
            "checked": protection is None,
            "why": "It carries another picture.",
        }

    return {
        "albums": [
            {
                "key": "offered",
                "album": "Glasshouse",
                "album_artist": "Juniper Vale",
                "tracks": 4,
                "status": "offered",
                "main_cover": {
                    "sha256": "f" * 64,
                    "source_path": r"M:\Music\Main Library\Juniper Vale\Glasshouse\01.mp3",
                    "width": 1200,
                    "height": 1200,
                    "bytes": 412_000,
                    "tracks": 3,
                    "renditions": 1,
                    "folders": [r"M:\Music\Main Library\Juniper Vale\Glasshouse"],
                },
                "odd_tracks": [{**odd(9, "Song 4"), "current": True}],
            },
            {
                "key": "tied",
                "album": "Northern Line",
                "album_artist": "Juniper Vale",
                "tracks": 6,
                "status": "needs_choice",
                "main_cover": None,
                "odd_tracks": [],
                "candidates": [
                    candidate("a" * 64, 700, "01.mp3", [odd(3, "Three"), odd(4, "Four", "kept")]),
                    candidate("b" * 64, 600, "03.mp3", [odd(1, "One"), odd(2, "Two")]),
                    candidate(
                        "c" * 64,
                        200,
                        "05.mp3",
                        [odd(1, "One")],
                        skipped="small",
                        why="Its main cover is only 200 x 200 px.",
                    ),
                ],
            },
        ],
        "tracks_left_out": 0,
        "confirmation_id": "c",
    }


def test_the_tied_pictures_are_shown_side_by_side_and_none_is_preselected(qtbot: Any) -> None:
    spec = mixed_covers_spec(_tie_preview(), {})
    assert spec is not None
    offered, tied = spec.cover_sections
    assert not offered.tie and tied.tie and tied.key == "tied" and tied.choices == ()
    assert [option.key for option in tied.candidates] == ["a" * 64, "b" * 64, "c" * 64]
    assert "700 \u00d7 700 px" in tied.candidates[0].picture.caption
    assert "carried by 2 of 6 tracks" in tied.candidates[0].picture.caption
    assert not tied.candidates[2].selectable and "200 x 200" in tied.candidates[2].note
    assert "no clear main cover" in spec.summary
    # The kept track counts as protected once, however many pictures would write it.
    assert any("1 track has a reviewed" in problem for problem in spec.problems)
    # The button counts the offered album's track only.
    assert spec.title == "Write the cover to 1 track"
    assert "( ) Use this cover: 700" in spec.plain_text()

    panel = WriteConfirmationPanel(spec)
    qtbot.addWidget(panel)
    panel.resize(900, 900)
    radios = panel.candidate_buttons["tied"]
    assert set(radios) == {"a" * 64, "b" * 64, "c" * 64}
    assert not any(radio.isChecked() for radio in radios.values())
    assert not radios["c" * 64].isEnabled()
    cards = panel.findChildren(QWidget, "coverCandidateCard")
    assert len(cards) == 3
    # Side by side: one row, left to right.
    lefts = [card.geometry().left() for card in cards]
    assert len({card.geometry().top() for card in cards}) == 1 and lefts == sorted(lefts)
    assert panel.tie_pending_label.isVisibleTo(panel)
    assert "Northern Line" in panel.tie_pending_label.text()
    assert panel.confirm_button.text() == "Write the cover to 1 track"
    assert panel.chosen_keys() == {"9"} and panel.chosen_picks() == {}

    # Picking the first picture lists its tracks; the kept one starts unchecked.
    assert panel.pick("tied", "a" * 64)
    assert panel.chosen_picks() == {"tied": "a" * 64}
    assert set(panel.choice_boxes) == {"9", "3", "4"}
    assert panel.choice_boxes["3"].isChecked() and not panel.choice_boxes["4"].isChecked()
    assert panel.confirm_button.text() == "Write the cover to 2 tracks"
    assert not panel.tie_pending_label.isVisibleTo(panel)
    assert cards[0].property("picked") is True and cards[1].property("picked") is False
    # Picking another recomputes the rows.
    panel.choice_boxes["4"].setChecked(True)
    assert panel.pick("tied", "b" * 64)
    assert set(panel.choice_boxes) == {"9", "1", "2"}
    assert panel.chosen_keys() == {"9", "1", "2"}
    assert panel.confirm_button.text() == "Write the cover to 3 tracks"
    assert not panel.pick("tied", "c" * 64)  # the small one cannot be picked


def test_the_button_stays_disabled_until_an_album_is_writable(qtbot: Any) -> None:
    preview = _tie_preview()
    preview["albums"] = preview["albums"][1:]
    preview["confirmation_id"] = None
    spec = mixed_covers_spec(preview, {})
    assert spec is not None and spec.title == "Write the cover to 0 tracks"
    panel = WriteConfirmationPanel(spec)
    qtbot.addWidget(panel)
    assert not panel.confirm_button.isEnabled()
    panel.pick("tied", "a" * 64)
    assert panel.confirm_button.isEnabled()
    panel.choice_boxes["3"].setChecked(False)
    assert not panel.confirm_button.isEnabled()


def _confirm_with(
    picks: dict[str, str], seen: list[WriteConfirmationPanel]
) -> Any:  # a MixedCoversHost.confirm
    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> CoverDecision | None:
        panel = WriteConfirmationPanel(spec)
        seen.append(panel)
        for album, option in picks.items():
            assert panel.pick(album, option)
            if spec.no_undo:  # nothing keeps the old pictures, so each track is the person's tick
                assert not panel.chosen_keys()
                for box in panel.findChildren(QCheckBox):
                    box.setChecked(True)
        return CoverDecision(panel.chosen_keys(), panel.chosen_picks())

    return confirm


def _with_host(flow: MixedCoversFlow, **changes: Any) -> None:
    fields = {name: getattr(flow.host, name) for name in flow.host.__dataclass_fields__}
    flow.host = type(flow.host)(**{**fields, **changes})


@pytest.mark.parametrize("keep", [True, False])
def test_choose_the_albums_main_cover_picks_and_writes_the_tied_picture(
    qtbot: Any, library: tuple[AutomationService, Path], keep: bool
) -> None:
    service, music = library
    service.update_settings({"backup_strategy": "full_file" if keep else "database_history"})
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        model = view.model
        row = next(row for row, entry in enumerate(model.rows) if entry.title == "Glasshouse")
        view.grid.setCurrentIndex(model.index(row, 0))
        view.set_details_visible(True)
        controller._current_changed()
        button = view.details.main_cover_button
        qtbot.waitUntil(lambda: button.text() == "Choose the album's main cover…", timeout=20_000)
        assert button.isEnabled() and button.property("kind") == "write"
        assert view.details.main_cover_note.text().startswith("No clear main cover")
        flow = controller.main_covers
        assert flow is not None
        seen: list[WriteConfirmationPanel] = []
        announced: list[tuple[str, str]] = []

        def choose(parent: QWidget, spec: WriteConfirmationSpec) -> CoverDecision | None:
            decision = _confirm_with({_key(): _sha(BLUE)}, seen)(parent, spec)
            service.update_settings(
                {"backup_strategy": "database_history" if keep else "full_file"}
            )
            return decision

        _with_host(
            flow,
            service_factory=lambda: service,
            confirm=choose,
            announce=lambda title, detail, _undo: announced.append((title, detail)),
        )
        button.click()
        qtbot.waitUntil(lambda: flow.last_result is not None and not flow.busy, timeout=30_000)
        (panel,) = seen
        qtbot.addWidget(panel)
        assert len(panel.candidate_buttons[_key()]) == 2
        assert flow.last_result is not None and flow.last_result["tracks_written"] == 2
        assert _cover(music / "Glasshouse" / "01.mp3") == BLUE
        assert _cover(music / "Glasshouse" / "02.mp3") == BLUE
        assert bool(flow.last_result["undo"]["operation_ids"]) is keep
        assert all(Path(r["backup_path"]).exists() is keep for r in flow.last_result["receipts"])
        if keep:
            assert announced == [
                ("Wrote the album's main cover to 2 tracks", "1 album · backups verified")
            ]
        else:
            assert "cannot be undone" in announced[0][1]
    finally:
        window.close()


def test_several_albums_skip_and_name_the_unpicked_tie(
    qtbot: Any, library: tuple[AutomationService, Path]
) -> None:
    service, music = library
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    try:
        controller = _open_albums(qtbot, window)
        flow = controller.main_covers
        assert flow is not None
        seen: list[WriteConfirmationPanel] = []
        announced: list[tuple[str, str]] = []
        _with_host(
            flow,
            confirm=_confirm_with({_key(): _sha(RED)}, seen),
            announce=lambda title, detail, _undo: announced.append((title, detail)),
        )
        lantern = music / "Lantern" / "02.mp3"
        before = lantern.read_bytes()
        assert flow.start([_key(), _key("lantern")])
        qtbot.waitUntil(lambda: flow.last_result is not None and not flow.busy, timeout=30_000)
        (panel,) = seen
        qtbot.addWidget(panel)
        assert set(panel.candidate_buttons) == {_key(), _key("lantern")}
        assert flow.last_unpicked == ("Lantern · Juniper Vale",)
        assert flow.last_result is not None and flow.last_result["tracks_written"] == 2
        assert _cover(music / "Glasshouse" / "03.mp3") == RED
        assert lantern.read_bytes() == before
        ((title, detail),) = announced
        assert title == "Wrote the album's main cover to 2 tracks"
        assert "skipped (no cover picked): Lantern · Juniper Vale" in detail
    finally:
        window.close()


def test_a_test_adapter_picks_nothing_and_the_tie_is_skipped(
    qtbot: Any, library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    service, music = library
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    try:
        controller = _open_albums(qtbot, window)
        flow = controller.main_covers
        assert flow is not None
        statuses: list[str] = []
        _with_host(flow, status=statuses.append)
        before = (music / "Glasshouse" / "01.mp3").read_bytes()
        assert flow.start([_key()])
        qtbot.waitUntil(
            lambda: any("no track checked" in text for text in statuses), timeout=30_000
        )
        assert flow.last_unpicked == ("Glasshouse · Juniper Vale",)
        assert (music / "Glasshouse" / "01.mp3").read_bytes() == before
    finally:
        window.close()
