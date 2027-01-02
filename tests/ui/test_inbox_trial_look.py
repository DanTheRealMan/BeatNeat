"""Optional offscreen comparisons with the Inbox boards, using a real synthetic run."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QDialog
from scripts.trial.demo_music import ALBUMS
from tests.ui.inbox_pages import INBOX, MUSIC, Rules, Service, inbox_window
from tests.ui.test_inbox_look import HEIGHTS, Pages, picture, settle
from tests.unit.automation.test_inbox_run_real import world as world

from beatneat.automation import inbox_run
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.inbox_activity import InboxActivity, activity_row
from beatneat.ui.navigation_map import Workspace

OUTPUT = os.environ.get("INBOX_TRIAL_PICTURES", "")


def _trial(box: Any, patch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Read the operation replies before mounting the window. Replace only the scratch path."""
    snapshots = {}

    def neutral(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: neutral(v) for k, v in value.items()}
        if isinstance(value, list):
            return list(map(neutral, value))
        if isinstance(value, str):
            return value.replace(str(box.inbox), str(INBOX)).replace(str(box.music), str(MUSIC))
        return value

    def take(key: str) -> None:
        status = box.service.invoke("library.intake.status", {})["folders"][0]
        songs = box.service.invoke("library.intake.arrivals.list", {"folder": str(box.inbox)})[
            "items"
        ]
        snapshots[key] = (neutral(status), neutral(songs))

    box.rules.withdraw_permission(box.inbox)
    box.choose(move=True, destination=str(box.music))
    box.give()
    box.check()
    take("StatesNothing")
    first = ALBUMS[0]
    box.doubt.add(first.songs[2])
    # Script one ambiguous answer per delivery. The worker still makes and saves the
    # decision and does the real moves and tag writes in the temporary library.
    plan = box.service.plan_full_auto
    holds: dict[Path, str] = {}

    def answers(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = plan(*args, **kwargs)
        for item in result["items"]:
            if reason := holds.get(Path(item["path"])):
                item.update(
                    expected_outcome="manual_release_review",
                    requires_attention=True,
                    hold={"reason": reason},
                )
        return result

    patch.setattr(box.service, "plan_full_auto", answers)
    for i, title in enumerate(first.songs, 1):
        song = box.new.song(
            f"{first.title}/{title}.mp3",
            title=title,
            artist=first.artist,
            album_artist=first.artist,
            album=first.title,
            track=i,
            scan=False,
        )
        if i == 3:
            holds[song] = "proposal_names_another_version"
    (box.inbox / "Envelope.zip").write_bytes(b"sample")
    box.check(20)
    take("Inbox")
    snapshots["Activity"] = neutral(
        box.service.invoke("library.intake.arrivals.list", {"by_run": True})["items"]
    )
    assert snapshots["Activity"]
    filed = [song for song in snapshots["Inbox"][1] if song["state"] == "filed"]
    assert filed and all(
        Path(song["library_path"]).is_relative_to(MUSIC)
        and not Path(song["library_path"]).is_relative_to(INBOX)
        for song in filed
    )
    second = ALBUMS[1]
    box.doubt.add(second.songs[-1])
    for i, title in enumerate(second.songs, 1):
        song = box.new.song(
            f"{second.title}/{title}.mp3",
            title=title,
            artist=second.artist,
            album_artist=second.artist,
            album=second.title,
            track=i,
            scan=False,
        )

        if i == len(second.songs):
            holds[song] = "proposal_without_release"

    def working(_done: int, _total: int, step: str) -> None:
        if step == "file" and inbox_run.live_progress().get("filed") and "Working" not in snapshots:
            take("Working")

    box.check(20, checkpoint=working)
    assert snapshots["Working"][0]["progress"]["waits"]
    if "States" not in os.environ.get("INBOX_PAGES", "States"):
        return snapshots
    box.service.invoke("library.intake.pause", {"folder": str(box.inbox)})
    take("StatesPaused")
    box.service.invoke("library.intake.resume", {"folder": str(box.inbox)})
    with patch.context() as local:

        def offline(*_: Any) -> None:
            raise OSError

        local.setattr(inbox_run, "_land", offline)
        box.check(20)
        take("StatesAway")
    with patch.context() as local:

        def full(*_: Any) -> None:
            raise inbox_run.Stop("space")

        local.setattr(inbox_run, "_land", full)
        box.check(20)
        take("StatesStopped")
    with patch.context() as local:
        local.setattr(inbox_run, "_too_many", lambda *_: True)
        box.song("Delivery/Another.mp3", 7)
        box.check(20)
        take("StatesMany")
    return snapshots


def _beside(dest: Path, key: str, width: int, built: QImage) -> None:
    """The old comparison sheets hold the rendered boards at the left edge."""
    board = dest.parent / "look" / f"{key}.png"
    if not board.exists():
        board = dest.parent / "look" / (key.split("-")[0] + "-Light.png")
    if not board.exists():
        assert built.save(str(dest / f"{key}-no-drawing.png"))
        return
    original = QImage(str(board))
    right = 1440 if "1080" not in board.stem else 1080
    left = original.width() - right - 60
    drawing = original.copy(20, 40, left, original.height() - 60)
    if width != right:
        drawing = drawing.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
    scale = built.devicePixelRatio()
    built.setDevicePixelRatio(1)
    if scale != 1:
        drawing = drawing.scaledToWidth(int(drawing.width() * scale))
    canvas = QImage(
        drawing.width() + built.width() + 24,
        max(drawing.height(), built.height()),
        QImage.Format.Format_RGB32,
    )
    canvas.fill(Qt.GlobalColor.lightGray)
    paint = QPainter(canvas)
    paint.drawImage(0, 0, drawing)
    paint.drawImage(drawing.width() + 24, 0, built)
    paint.end()
    assert canvas.save(str(dest / f"{key}.png"))


@pytest.mark.skipif(not OUTPUT, reason="Only for reviewing Inbox pictures")
@pytest.mark.parametrize("language", os.environ.get("INBOX_LANGUAGE", "en").split(","))
def test_trial_pictures(
    world: Any, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    dest = Path(OUTPUT)
    if "," in os.environ.get("INBOX_LANGUAGE", ""):
        dest /= language
    dest.mkdir(exist_ok=True, parents=True)
    rules, service = Rules(), Service()
    with using_catalog(load_catalog(language)):
        snapshots = _trial(world, monkeypatch)
        for theme in os.environ.get("INBOX_THEME", "light,dark").split(","):
            with monkeypatch.context() as local:
                _draw(tmp_path, local, theme, rules, service, qtbot, snapshots, dest)


def _draw(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    rules: Rules,
    service: Service,
    qtbot: Any,
    snapshots: dict[str, Any],
    dest: Path,
) -> None:
    place = tmp_path / theme
    place.mkdir()
    with inbox_window(
        monkeypatch,
        place,
        rules=rules,
        service=service,
        theme="midnight" if theme == "dark" else theme,
    ) as window:
        window.show()
        pages = Pages(window, service, rules, qtbot)
        normal = service.status, service.songs
        for name, show in (pages.all() | {"Working": pages.inbox, "Songs": pages.activity}).items():
            if name not in os.environ.get("INBOX_PAGES", ",".join(pages.all())).split(","):
                continue
            service.status, service.songs = normal
            actual = "Inbox" if name == "InboxMenus" else name
            live = actual in snapshots
            if live and name != "Activity":
                service.status, service.songs = snapshots[actual]
            for width, height in zip((1440, 1080), HEIGHTS.get(name, (900, 700)), strict=True):
                window.resize(width, height)
                settle()
                if name in {"Activity", "Songs"}:
                    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
                    window.activity_workspace.show_inbox_runs(
                        [activity_row(r) for r in snapshots["Activity"]],
                        lambda: service,
                        writable=lambda: True,
                    )
                    shown = window.activity_workspace
                    if name == "Songs":
                        view = shown.inbox_area.findChild(InboxActivity)
                        view.albums._button(0, 3).click()
                elif live:
                    shown = pages.inbox(choices=name == "InboxMenus")
                else:
                    shown = show()
                qtbot.wait(80)
                strip = window.job_surface_controller.inbox_strip
                strip.update_run(service.status["progress"] if name == "Working" else {})
                if name == "Working":
                    shown.view.verticalScrollBar().setValue(
                        shown.view.verticalScrollBar().maximum()
                    )
                suffix = theme.title() + ("" if width == 1440 else "1080")
                dialog = shown if isinstance(shown, QDialog) else None
                built = picture(window, dialog).toImage()
                if os.environ.get("INBOX_ONLY_BUILT"):
                    assert built.save(str(dest / f"{name}-{suffix}.png"))
                else:
                    _beside(dest, f"{name}-{suffix}", width, built)
