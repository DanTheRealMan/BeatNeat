"""Format conversion on the shared tool page (0.9.10): the recipe, the plan, the conversion and
Undo. Every service here is a stand-in that answers from made-up names."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.automation.desktop_server import (
    DesktopServerDisconnected,
    DesktopServerRefused,
)
from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.format_conversion_files import journal_files, plan_row, why
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.job_choices import answer_with
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.window_text import BREAK_MARK

COUNT = "library.convert_formats.plan"
PLAN = "library.convert_formats.preview"
EXECUTE = "library.convert_formats.execute"
UNDO = "library.convert_formats.undo"
RUN = "b" * 32


def _item(source: Path | str, **values: Any) -> dict[str, Any]:
    path = Path(source)
    return {
        "source": str(path),
        "target": str(path.with_suffix(".flac")),
        "status": "ready",
        "retire_source": False,
        "audio": {"verification": "identical_pcm"},
        "quality_loss": "",
        "source_identity": {"size_bytes": 1024**2},
        **values,
    }


def _run(status: str, **values: Any) -> dict[str, Any]:
    return {"status": status, "run_id": RUN, "progress": {}, **values}


def _converted(*sources: Path | str, state: str = "COMMITTED", message: str = "") -> dict[str, Any]:
    return {
        "items": [
            {
                "id": f"{number:032x}",
                "state": state,
                "scope": str(source),
                "message": message or "Converted and verified.",
            }
            for number, source in enumerate(sources, start=1)
        ]
    }


class _Service:
    """The operations the page calls, without a file or a database."""

    def __init__(self, items: list[dict[str, Any]], **counts: int) -> None:
        self.items = items
        self.counts = {f".{kind}": count for kind, count in counts.items()}
        self.away: dict[str, int] = {}
        self.location = "beside"
        self.plan_values: dict[str, Any] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.runs: list[dict[str, Any]] = [_run("completed", result=_converted())]
        self.undo: Callable[[str], dict[str, Any]] = lambda _operation: {"state": "UNDONE"}
        self.operation_runs = SimpleNamespace(background=False)
        self.controls: list[Any] = []
        # What the journal knows of the files; None: it could not be read.
        self.known: dict[str, Any] | None = None
        # The conversions that began before the page was opened, the newest first.
        self.earlier: list[dict[str, Any]] = []

    def journal(self, _service: Any, _confirmation: str) -> dict[str, Any] | None:
        return self.known

    def list_operation_runs(self, *, operation: str, limit: int) -> dict[str, Any]:
        assert operation == EXECUTE
        return {"runs": self.earlier[:limit]}

    def derived_writes_allowed(self) -> bool:
        return True

    def invoke(
        self, operation: str, arguments: dict[str, Any], controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        self.controls.append(controls)
        if operation == COUNT:
            total = sum(self.counts.values())
            return {"total": total, "extensions": self.counts, **self.away}
        if operation == UNDO:
            return self.undo(arguments["operation_id"])
        return {
            "confirmation_id": "a" * 64,
            "location": arguments["request"]["location"],
            "items": self.items,
            "ready_count": sum(item["status"] == "ready" for item in self.items),
            "total": len(self.items),
            **self.plan_values,
        }

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        self.calls.append((operation, {**arguments, "transport": transport}))
        return self._next()

    def get_operation_run(self, run_id: str) -> dict[str, Any]:
        assert run_id == RUN
        return self._next()

    def _next(self) -> dict[str, Any]:
        return self.runs.pop(0) if len(self.runs) > 1 else self.runs[0]

    def asked(self, operation: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.calls if name == operation]


def _page(
    qtbot: Any,
    service: Any,
    *selected: Path,
    confirm: Callable[[QWidget, Any], bool] = lambda *_: True,
    settings: UserSettings | None = None,
) -> FormatConversionPage:
    journal = getattr(service, "journal", journal_files)
    page = FormatConversionPage(lambda: service, confirm=confirm, journal=journal)
    qtbot.addWidget(page)
    page.open_selection(selected, settings or UserSettings())
    page.resize(1040, 760)
    page.show()
    _idle(qtbot, page)
    return page


def _idle(qtbot: Any, page: FormatConversionPage) -> None:
    qtbot.waitUntil(lambda: not (page._work.busy or page._counter.busy))


def _plan(qtbot: Any, page: FormatConversionPage) -> None:
    page.plan_button.click()
    qtbot.waitUntil(lambda: not page._work.busy)


def _choose(box: Any, value: object) -> None:
    box.setCurrentIndex(box.findData(value))


def _cells(page: FormatConversionPage, column: int) -> list[str]:
    model = page.files.model()
    return [model.index(row, column).data() for row in range(model.rowCount())]


# The recipe ---------------------------------------------------------------------------------------


def test_a_read_only_window_cannot_save_a_plan(qtbot: Any) -> None:
    from beatneat.ui.action_availability import ReadOnlyReason

    page = _page(qtbot, _Service([], wav=1))
    page.write_blocker = lambda *_: "Another window writes."
    page.refresh_write_access()
    assert page.notice.isVisible() and not page.plan_button.isEnabled()
    page.write_blocker = lambda action, _retry: ReadOnlyReason("Only reads.", action, lambda: None)
    page.refresh_write_access()
    assert page.notice.switch_button.isVisible() and not page.plan_button.isEnabled()
    page.write_blocker = None
    page.refresh_write_access()
    assert page.plan_button.isEnabled()
    page.shutdown()


def test_without_a_selection_the_page_starts_with_wav_and_shn_of_the_whole_library(
    qtbot: Any,
) -> None:
    service = _Service([], flac=1200, wav=8, wave=1, shn=3)
    page = _page(qtbot, service)

    assert page.scope_kind.currentData() == "library"
    assert page.recipe.recipes.value() == "wav"
    # The whole Library is one scope; its files are counted from the last scan.
    assert service.asked(COUNT)[0]["request"]["scope"] == {"library": True}
    assert page.recipe.what.count_label.text() == "1,212 music files by the last scan."
    kinds = page.recipe.what.kinds.buttons
    assert {name: button.isChecked() for name, button in kinds.items()} == {
        "flac": False,
        "wav": True,
        "shn": True,
    }
    assert kinds["wav"].text() == "WAV  9"
    words = "Convert 12 WAV and SHN files in the whole Library to FLAC, level 8, in place of the "
    assert page.recipe.sentence.accessibleName() == words + "originals."
    assert "<b>12 WAV and SHN files</b>" in page.recipe.sentence.text()
    page.shutdown()


def test_with_a_selection_the_page_converts_it_with_my_own_recipe(
    qtbot: Any, tmp_path: Path
) -> None:
    service = _Service([])
    songs = [tmp_path / f"{number}.{end}" for number, end in enumerate(("mp3", "wav", "flac"))]
    page = _page(qtbot, service, *songs)

    assert page.scope_kind.currentData() == "paths"
    assert page.recipe.recipes.value() == "own"
    # What Library selected needs no look at the folders, and the FLAC file has the format.
    assert service.calls == []
    assert page.recipe.count() == 2
    assert page._request()["scope"] == {"paths": [str(song) for song in songs], "suffixes": []}
    page.shutdown()


def test_a_choice_that_no_longer_fits_a_ready_made_recipe_is_my_own(qtbot: Any) -> None:
    page = _page(qtbot, _Service([], wav=4, flac=10))
    recipes = page.recipe.recipes

    recipes.buttons["mp3"].click()
    assert page.target.currentData() == "mp3"
    assert page.location.currentData() == "export_only"
    assert page._request()["mp3_preset"] == "v0"
    assert not page.plan_button.isEnabled()
    assert page.summary.note_label.text() == "Choose the folder for the new files first."
    _choose(page.recipe.into.preset, "v2")
    assert recipes.value() == "own"
    _choose(page.recipe.into.preset, "v0")
    assert recipes.value() == "mp3"

    # Chosen by hand, My own recipe stays chosen and keeps what the cards say.
    recipes.buttons["own"].click()
    assert recipes.value() == "own"
    assert page.target.currentData() == "mp3"
    page.shutdown()


def test_the_ready_made_recipe_for_wav_follows_the_settings(qtbot: Any) -> None:
    settings = UserSettings(lossless_conversion_replace_originals=False)
    page = _page(qtbot, _Service([], wav=4), settings=settings)
    assert page.location.currentData() == "beside"
    page.shutdown()

    page = _page(
        qtbot, _Service([], wav=4), settings=UserSettings(lossless_conversion_enabled=False)
    )
    assert list(page.recipe.recipes.buttons) == ["alac", "mp3", "own"]
    assert page.recipe.recipes.value() == "own"
    page.shutdown()


def test_kinds_can_be_left_out_one_by_one(qtbot: Any) -> None:
    page = _page(qtbot, _Service([], wav=4, flac=10, mp3=7))
    kinds = page.recipe.what.kinds
    page.recipe.recipes.buttons["alac"].click()
    _choose(page.location, "beside")
    assert page.recipe.count() == 14

    kinds.buttons["flac"].click()
    assert page.recipe.count() == 4
    assert page._request()["scope"]["suffixes"] == [
        "aif",
        "aifc",
        "aiff",
        "ape",
        "shn",
        "tta",
        "wav",
        "wave",
        "wv",
    ]
    kinds.buttons["mp3"].click()
    assert page.recipe.count() == 11
    page.shutdown()


def test_nothing_to_convert_says_so_and_an_unscanned_kind_can_still_be_planned(qtbot: Any) -> None:
    service = _Service([], flac=10)
    service.away = {"out_of_reach_count": 4, "gone_count": 1}
    page = _page(qtbot, service)
    # What the last scan could not reach may hold such files, so it is named in the same card.
    assert page.recipe.what.count_label.text() == (
        "10 music files by the last scan. 4 were not there at the last scan. "
        "1 file is no longer there."
    )
    # An older scan did not list WAV and SHN files: Plan looks through the folders for them.
    assert page.recipe.count() is None
    assert page.plan_button.isEnabled()

    page.recipe.what.kinds.buttons["wav"].click()
    page.recipe.what.kinds.buttons["shn"].click()
    assert not page.plan_button.isEnabled()
    assert page.summary.note_label.text() == "Choose at least one kind of file."
    page.recipe.what.kinds.buttons["flac"].click()
    _choose(page.location, "beside")
    # What was switched off stays to be switched on again.
    assert set(page.recipe.what.kinds.buttons) == {"flac", "wav", "shn"}
    assert page.recipe.count() == 0
    assert page.summary.note_label.text() == "There is no file of these kinds here to convert."
    page.shutdown()


def test_a_folder_is_counted_when_it_is_typed_and_a_failed_count_says_why(
    qtbot: Any, tmp_path: Path
) -> None:
    service = _Service([], wav=4)
    page = _page(qtbot, service)
    _choose(page.scope_kind, "folder")
    assert page.summary.note_label.text() == "Choose a folder first."
    folder = page.recipe.what.folder
    folder.setText(str(tmp_path))
    before = len(service.asked(COUNT))
    assert before == 1
    folder.editingFinished.emit()
    _idle(qtbot, page)
    assert service.asked(COUNT)[-1]["request"]["scope"] == {"folder": str(tmp_path)}
    assert page.recipe.what.count_label.text() == "4 music files here."

    def away(*_args: Any, **_values: Any) -> dict[str, Any]:
        raise OSError("The drive is away")

    service.invoke = away  # type: ignore[method-assign]
    folder.setText(str(tmp_path / "Other"))
    folder.editingFinished.emit()
    _idle(qtbot, page)
    text = page.recipe.what.count_label.text()
    assert text == "The files could not be counted: The drive is away."
    page.shutdown()


def test_a_new_choice_stops_the_count_of_the_last_one(qtbot: Any, tmp_path: Path) -> None:
    release, stopped = Event(), []

    class Slow(_Service):
        def invoke(self, operation: str, arguments: Any, controls: Any = None) -> dict[str, Any]:
            if "library" in arguments["request"]["scope"]:
                release.wait(10)
                stopped.append(controls.hooks("items")["is_cancelled"]())
                return {"cancelled": True, "total": 0, "extensions": {}}
            return super().invoke(operation, arguments, controls)

    page = FormatConversionPage(lambda: Slow([], wav=2))
    qtbot.addWidget(page)
    page.open_selection((), UserSettings())
    assert page.recipe.what.count_label.text() == "Counting the files…"
    page.recipe.what.folder.setText(str(tmp_path))
    _choose(page.scope_kind, "folder")
    release.set()
    qtbot.waitUntil(lambda: page.recipe.what.count_label.text() == "2 music files here.")
    assert stopped == [True]
    page.shutdown()


def test_lossy_files_that_become_lossy_again_get_a_warning(qtbot: Any) -> None:
    service = _Service([_item("One.wav", quality_loss="lossy")], mp3=1, wav=1, opus=1)
    page = _page(qtbot, service)
    note = page.recipe.into.note
    assert note.text() == "Lossless: the new file holds the same samples."
    page.recipe.what.kinds.buttons["mp3"].click()
    _choose(page.target, "opus")
    _plan(qtbot, page)
    assert "lossy already" not in note.text() + page.summary.note_label.text()
    service.items.append(_item("Two.mp3", quality_loss="lossy_again"))
    _plan(qtbot, page)
    assert "lossy already" in page.summary.note_label.text()
    page.recipe.what.kinds.buttons["mp3"].click()
    assert "lossy already" not in note.text() + page.summary.note_label.text()
    page.shutdown()


# The plan -----------------------------------------------------------------------------------------


def test_a_plan_lists_every_file_and_why_one_is_left_out(qtbot: Any, tmp_path: Path) -> None:
    ready, clash = tmp_path / "Lantern Song.wav", tmp_path / "Tidewater.wav"
    service = _Service(
        [
            _item(ready),
            _item(clash, status="unavailable", reason="A file already has the new name."),
        ],
        wav=2,
    )
    page = _page(qtbot, service, ready, clash)
    assert not page.files.isVisible() and page.empty.isVisible()

    _plan(qtbot, page)

    assert page.files.isVisible() and not page.empty.isVisible()
    assert _cells(page, 0) == ["Lantern Song.wav", "Tidewater.wav"]
    assert _cells(page, 1) == ["Lantern Song.flac", ""]
    assert _cells(page, 3) == ["Same samples", "Left out: A file already has the new name."]
    assert page.summary.headline_label.text() == "1 of 2 files can be converted"
    assert page.write_button.text() == "Convert 1 file…"
    assert QApplication.focusWidget() is page.files
    page.chips.buttons["left"].click()
    assert _cells(page, 0) == ["Tidewater.wav"]
    page.shutdown()


@pytest.mark.parametrize("recipe", ("wav", "mp3", "own"))
def test_the_smallest_window_with_large_text_cuts_nothing_off(
    qtbot: Any, tmp_path: Path, recipe: str
) -> None:
    song = tmp_path / "A song with quite a long name for such a small window.wav"
    page = _page(qtbot, _Service([_item(song)], flac=18_402, mp3=9_120, wav=9, shn=3))
    page.setStyleSheet(stylesheet_for_theme("light", "large"))
    page.recipe.recipes.buttons[recipe].click()
    if recipe == "mp3":
        page.output.setText(str(tmp_path / "player" / ("Afolderwithoutanyspaces" * 6)))
    page.resize(740, 460)
    _idle(qtbot, page)
    _plan(qtbot, page)
    qtbot.wait(50)
    # A screen reader gets the path as it is, without the places where it may wrap.
    assert BREAK_MARK not in page.recipe.sentence.accessibleName()
    # The page scrolls down and never sideways, and the bar stays in sight.
    assert page.page_scroll.horizontalScrollBar().maximum() == 0
    button = page.write_button
    assert page.rect().contains(QRect(button.mapTo(page, QPoint(0, 0)), button.size()))
    # Whatever the focus reaches is scrolled into sight.
    page.activateWindow()
    page.plan_button.setFocus()
    page.page_scroll.ensureWidgetVisible(page.plan_button)
    assert not page.plan_button.visibleRegion().isEmpty()
    page.shutdown()


def test_a_plan_without_a_file_to_convert_says_so(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Tidewater.wav"
    service = _Service([])
    service.plan_values = {"confirmation_id": None, "same_extension_count": 2}
    page = _page(qtbot, service, song)
    _plan(qtbot, page)
    headline = page.summary.headline_label.text()
    assert headline == "There is no file of these kinds here to convert."
    assert "2 have this format already" in page.summary.note_label.text()
    assert not page.write_button.isEnabled()

    service.items = [_item(song, status="unavailable", reason="The file cannot be read.")]
    _plan(qtbot, page)
    assert page.summary.headline_label.text() == "0 of 1 file can be converted"
    assert page.bar.why_label.text() == "1 left out" and not page.write_button.isEnabled()
    page.shutdown()


def test_a_changed_recipe_needs_a_new_plan_and_the_same_one_again_does_not(
    qtbot: Any, tmp_path: Path
) -> None:
    song = tmp_path / "Lantern Song.wav"
    page = _page(qtbot, _Service([_item(song)]), song)
    _plan(qtbot, page)
    assert page.write_button.isEnabled()

    _choose(page.target, "alac")
    assert not page.write_button.isEnabled()
    assert "changed the recipe" in page.bar.why_label.text()
    _choose(page.target, "flac")
    assert page.write_button.isEnabled()
    page.shutdown()


def test_a_cancelled_plan_writes_nothing_and_never_passes_an_older_plan_off_as_its_own(
    qtbot: Any, tmp_path: Path
) -> None:
    song = tmp_path / "Lantern Song.wav"
    service = _Service([_item(song)])
    page = _page(qtbot, service, song)
    _plan(qtbot, page)
    _choose(page.target, "alac")
    release = Event()

    def slow(_operation: str, _arguments: Any, controls: Any = None) -> dict[str, Any]:
        hooks = controls.hooks("items")
        hooks["progress"](3, 12, "Tidewater.wav")
        release.wait(10)
        assert hooks["is_cancelled"]()
        return {"cancelled": True, "items": [], "confirmation_id": None}

    service.invoke = slow  # type: ignore[method-assign]
    page.plan_button.click()
    qtbot.waitUntil(lambda: page.run_line.progress_bar.maximum() == 12)
    assert page.run_line.title_label.text() == "Planning the conversion"
    assert "Tidewater.wav" in page.run_line.progress_label.text()
    assert not page.recipe.isEnabled() and page.cancel_button.isEnabled()
    old_visible = page.files.isVisible() or page.filters.isVisible() or page.details.isVisible()
    planning_label = page.bar.selection_label.text()
    page.cancel_button.click()
    release.set()
    _idle(qtbot, page)

    assert page.outcome.isVisible()
    assert "Nothing was planned" in page.outcome.message_label.text()
    assert not old_visible
    assert page.files.isVisible() and page.filters.isVisible() and page.details.isVisible()
    assert planning_label == "Planning the conversion"
    # The list is still the FLAC plan, and the recipe says ALAC.
    assert not page.write_button.isEnabled()
    _choose(page.target, "flac")
    assert page.write_button.isEnabled()
    page.shutdown()


def test_a_plan_that_fails_says_why(qtbot: Any, tmp_path: Path) -> None:
    service = _Service([])
    page = _page(qtbot, service, tmp_path / "Lantern Song.wav")

    def away(*_args: Any, **_values: Any) -> dict[str, Any]:
        raise ValueError("The drive is away")

    service.invoke = away  # type: ignore[method-assign]
    _plan(qtbot, page)
    assert page.outcome.message_label.text() == "The plan did not work: The drive is away."
    assert QApplication.focusWidget() is page.outcome
    page.shutdown()


@pytest.mark.parametrize(
    ("location", "effect"),
    [
        ("beside", "The original stays beside the new file."),
        ("replace", "The original goes to the recovery folder."),
        ("mirror_tree", "The original stays where it is."),
        ("export_only", "The original stays where it is."),
    ],
)
def test_the_question_describes_the_place_the_plan_was_made_for(
    qtbot: Any, tmp_path: Path, location: str, effect: str
) -> None:
    asked: list[Any] = []

    def decline(_parent: QWidget, spec: Any) -> bool:
        asked.append(spec)
        return False

    song = tmp_path / "Song.wav"
    service = _Service([_item(song, retire_source=location == "replace")])
    page = _page(qtbot, service, song, confirm=decline)
    page.output.setText(str(tmp_path / "Copies"))
    _choose(page.location, location)
    _plan(qtbot, page)
    page.write_button.click()

    (spec,) = asked
    assert effect in spec.summary and "1 track " in spec.summary
    # 0.9.10: the name with its folder in the list, both whole paths on hover.
    assert spec.rows[0].after == str(Path(tmp_path.name, "Song.flac"))
    assert spec.rows[0].tooltip == f"{song} → {song.with_suffix('.flac')}"
    if location == "replace":
        assert "Undo brings it back" in spec.reversibility
        assert spec.rows[0].before == str(Path(tmp_path.name, "Song.wav"))
    else:
        # A crossed-out path means a file is leaving.
        assert spec.rows[0].before is None
        assert "original stays" in spec.reversibility.lower()
    # A declined question converts nothing, and the plan stands.
    assert service.asked(EXECUTE) == []
    assert page.write_button.isEnabled()
    page.shutdown()


def test_the_question_names_lossy_files_left_out_ones_and_playlists(
    qtbot: Any, tmp_path: Path
) -> None:
    asked: list[Any] = []
    lossy = {
        "audio": {"verification": "duration_and_fingerprint"},
        "quality_loss": "lossy_again",
        "retire_source": True,
    }
    songs = [tmp_path / f"{name}.mp3" for name in ("Shoreline", "Cinder", "Tidewater")]
    service = _Service(
        [
            _item(songs[0], **lossy, named_in=["Album.cue"]),
            _item(songs[1], **lossy, named_in=["Album.cue"]),
            _item(songs[2], status="unavailable", reason="The file cannot be read."),
        ]
    )
    lists = [
        {
            "original": {"identity": {"path": str(tmp_path / f"{name}.m3u8")}},
            "entries": [{"line": 1, "before": "Shoreline.mp3", "after": "Shoreline.flac"}],
        }
        for name in ("Evening", "Morning")
    ]
    service.plan_values = {"playlist_edits": lists}
    page = _page(
        qtbot, service, *songs, confirm=lambda _parent, spec: bool(asked.append(spec)) or False
    )
    _plan(qtbot, page)
    assert page.bar.why_label.text() == "1 left out · 2 playlists follow"
    page.write_button.click()
    (spec,) = asked
    assert spec.title == "Convert 2 files?"
    assert spec.confirm_label == "Convert 2 files"
    assert spec.problems == (
        "2 files are lossy already. Converting them again loses more quality for good.",
        "2 better originals leave their folders. Their copies in the recovery folder keep the "
        "full quality.",
        "This cue or checksum file will still name the old files: Album.cue. BeatNeat doesn't "
        "change it.",
    )
    assert spec.unchanged == (
        "1 file that the plan leaves out",
        "files that are not in this list",
    )
    page.shutdown()


def test_the_details_report_tags_and_files_that_stay_behind() -> None:
    shown = why(
        plan_row(
            _item(
                "One.wav",
                tag_note="Copies title and front cover.",
                unmapped_fields=["Invalid date 70s"],
                sidecars=["One.tag"],
            ),
            ("cover.jpg",),
        )
    )
    facts = dict(shown.facts)
    assert facts["Tags"] == "Copies title and front cover."
    assert facts["Tags left out"] == "Invalid date 70s"
    assert facts["Not copied"] == "One.tag"
    assert facts["Copied along"] == "cover.jpg"
    assert facts["Original"] == "stays where it is"
    # A crossed-out name means that the file leaves: only a replaced original does.
    assert facts["New file"] == "One.flac" and shown.changes == ()
    replaced = why(plan_row(_item("One.wav", retire_source=True)))
    assert [(change.now, change.after) for _name, change in replaced.changes] == [
        ("One.wav", "One.flac")
    ]
    assert "New file" not in dict(replaced.facts)
    for state in ("failed", "undone", "recovery", "unsure", "same"):
        ended = why(replace(plan_row(_item("One.wav", retire_source=True)), state=state))
        assert ended.changes == () and dict(ended.facts)["New file"] == "One.flac"
        assert "Original" not in dict(ended.facts)


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_the_details_explain_the_separate_artist_list_once(language: str) -> None:
    warning = "The converted file will leave out the separate artist list (ARTISTS)."
    item = _item(
        "One.flac",
        tags_to_copy=["artist"],
        tag_note="Copies artist.",
        song_artists_note=warning,
        unmapped_fields=["Artists", "Mood"],
    )
    with using_catalog(load_catalog(language)):
        details = "\n".join(value for _name, value in why(plan_row(item)).facts)
    assert (warning in details) == (language == "en")
    assert details.count("(ARTISTS)") == 1
    assert "Artists," not in details
    assert "Mood" in details


# The conversion -----------------------------------------------------------------------------------


def test_verified_copy_finishes_the_last_progress_count(qtbot: Any, tmp_path: Path) -> None:
    source = tmp_path / "Song.wav"
    service = _Service([_item(source)])
    stale = {"done": 0, "total": 1, "percent": 0, "waiting_seconds": 0, "line": "0 of 1 files"}
    service.runs = [
        _run("running", progress=stale),
        _run("completed", progress=stale, result=_converted(source)),
    ]
    page = _page(qtbot, service, source)
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(lambda: _cells(page, 3) == ["Converted"])
    assert page.job.progress.done == page.job.progress.total == 1
    assert "1 of 1" in page.job.line()
    assert page.run_line.progress_bar.value() == 100
    assert "1 of 1" in page.run_line.progress_label.text()
    page.shutdown()


@pytest.mark.parametrize("via_server", [False, True])
def test_a_selection_is_planned_and_converted_after_the_question(
    qtbot: Any, tmp_path: Path, via_server: bool
) -> None:
    source = tmp_path / "Track.wav"
    service = _Service([_item(source)])
    service.runs = [
        _run("running", progress={"percent": 25, "done": 1, "total": 4, "eta_seconds": 90}),
        _run("completed", progress={"percent": 100}, result=_converted(source)),
    ]
    made: list[object] = []

    def factory() -> Any:
        made.append(True)
        if not via_server:
            return service
        server = SimpleNamespace(
            call=lambda operation, arguments, **_values: service.invoke(operation, arguments),
            run_operation=lambda operation, arguments, **_values: service.invoke(
                operation, arguments
            ),
            submit=lambda operation, arguments, **_values: service.submit_operation_run(
                operation, arguments, transport="api"
            ),
            get=lambda run_id, **_values: service.get_operation_run(run_id),
        )
        # The count of the files, and a look at the earlier runs, are not a change.
        server.list = lambda **values: service.list_operation_runs(operation=EXECUTE, limit=1)
        return ToolServerService(object(), server)

    page = FormatConversionPage(factory, confirm=lambda *_: True, journal=service.journal)
    qtbot.addWidget(page)
    page.show()
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    page.open_selection((source,), UserSettings())
    _idle(qtbot, page)
    page.plan_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert _cells(page, 3) == ["Same samples"]

    page.write_button.click()
    qtbot.waitUntil(lambda: page.run_line.progress_bar.value() == 25)
    assert page.job.active()
    assert "1 of 4 files done" in page.job.line()
    assert "2 min left" in page.job.line()
    converting_label = page.bar.selection_label.text()
    assert not page.plan_button.isEnabled() and not page.recipe.isEnabled()
    qtbot.waitUntil(lambda: _cells(page, 3) == ["Converted"])

    assert not page.job.active()
    (executed,) = service.asked(EXECUTE)
    assert executed["confirmation_id"] == "a" * 64
    assert executed["transport"] == ("api" if via_server else "desktop")
    assert len(made) == 1 and wrote == [True]
    assert page.outcome.message_label.text() == "Converted 1 file to FLAC, level 8."
    assert "Nothing planned" not in page.summary.headline_label.text()
    assert "Nothing to convert" not in page.bar.selection_label.text()
    assert converting_label == "Converting formats"
    assert page.undo_button.isVisible()
    # A plan is good for one conversion.
    assert not page.write_button.isEnabled()
    page.shutdown()


def test_the_first_files_of_a_large_choice_need_a_plan_and_a_question_of_their_own(
    qtbot: Any, tmp_path: Path
) -> None:
    sources = tuple(tmp_path / f"Track {number:04}.wav" for number in range(1_001))
    submitted: list[str] = []
    asked: list[Any] = []
    answer = [True]

    class Large(_Service):
        def invoke(self, operation: str, arguments: Any, controls: Any = None) -> dict[str, Any]:
            request = arguments["request"]
            self.calls.append((operation, arguments))
            first = request.get("pilot_first", False)
            chosen = sources[:50] if first else [Path(p) for p in request["scope"]["paths"]]
            left = {"pilot": {"remaining_paths": [str(path) for path in sources[50:]]}}
            return {
                "confirmation_id": ("a" if first else "b") * 64,
                "location": "beside",
                "items": [_item(path) for path in chosen],
                **(left if first else {}),
            }

        def submit_operation_run(
            self, _operation: str, arguments: Any, *, transport: str
        ) -> dict[str, Any]:
            submitted.append(arguments["confirmation_id"])
            return _run("completed", result=_converted(*sources[:50]))

    def confirm(_parent: QWidget, spec: Any) -> bool:
        asked.append(spec)
        return answer[0]

    service = Large([])
    page = _page(qtbot, service, *sources, confirm=confirm)
    _choose(page.location, "mirror_tree")
    assert not page.pilot_first.isVisibleTo(page)
    _choose(page.location, "beside")
    assert page.pilot_first.isVisibleTo(page) and page.pilot_first.isChecked()
    _plan(qtbot, page)
    assert page.summary.headline_label.text() == "The first 50 of 1,001 files, to try the recipe"
    page.write_button.click()
    qtbot.waitUntil(lambda: page.outcome.isVisible() and not page._work.busy)
    assert page.plan_button.text() == "Plan the other 951 files"
    assert asked[0].title == "Convert the first 50 files?"
    assert submitted == ["a" * 64]
    assert len(service.asked(PLAN)) == 1
    assert page.summary.headline_label.text() == "951 files are left to convert"
    # With another recipe Plan is about the whole choice again.
    _choose(page.target, "alac")
    assert page.plan_button.text() == "Plan"
    _choose(page.target, "flac")
    assert page.plan_button.text() == "Plan the other 951 files"

    _plan(qtbot, page)
    request = service.asked(PLAN)[-1]["request"]
    assert request["scope"] == {"paths": [str(path) for path in sources[50:]]}
    assert not request["pilot_first"]
    # Planning again is about the same files, not about the first ones.
    _plan(qtbot, page)
    assert service.asked(PLAN)[-1]["request"] == request
    answer[0] = False
    page.write_button.click()
    assert submitted == ["a" * 64] and len(asked) == 2
    answer[0] = True
    page.write_button.click()
    qtbot.waitUntil(lambda: submitted == ["a" * 64, "b" * 64])
    page.shutdown()


def test_a_file_that_failed_is_named_with_its_reason(qtbot: Any, tmp_path: Path) -> None:
    songs = [tmp_path / f"{name}.wav" for name in ("Shoreline", "Cinder", "Tidewater")]
    service = _Service([_item(song) for song in songs])
    done, failed = _converted(songs[0]), _converted(songs[1], state="FAILED", message="It changed")
    service.runs = [_run("completed", result={"items": [*done["items"], *failed["items"]]})]
    page = _page(qtbot, service, *songs)
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(lambda: page.outcome.isVisible())
    assert _cells(page, 3) == ["Converted", "Not converted: It changed", "Not converted"]
    assert page.outcome.message_label.text() == (
        "Converted 1 file to FLAC, level 8. 1 was not converted: It changed. "
        "1 file was not reached."
    )
    page.chips.buttons["failed"].click()
    assert _cells(page, 0) == ["Cinder.wav", "Tidewater.wav"]
    page.shutdown()


def test_a_refused_start_keeps_the_plan_and_a_lost_one_points_to_activity(
    qtbot: Any, tmp_path: Path
) -> None:
    song = tmp_path / "Lantern Song.wav"
    service = _Service([_item(song)])
    errors: list[Exception] = [
        DesktopServerRefused("Another job writes", status=409),
        DesktopServerDisconnected("No answer"),
    ]

    def submit(*_args: Any, **_values: Any) -> dict[str, Any]:
        raise errors.pop(0)

    service.submit_operation_run = submit  # type: ignore[method-assign]
    page = _page(qtbot, service, song)
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    _plan(qtbot, page)
    page.write_button.click()
    _idle(qtbot, page)
    assert page.outcome.message_label.text() == "Nothing was converted. Another job writes."
    assert page.write_button.isEnabled() and wrote == []

    page.write_button.click()
    _idle(qtbot, page)
    assert "may have started all the same: No answer." in page.outcome.message_label.text()
    assert _cells(page, 3) == ["Look in Activity"]
    assert not page.write_button.isEnabled() and wrote == [True]
    page.shutdown()


def test_cancel_asks_first_says_converted_files_stay_and_sends_the_runs_cancel(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.61: Cancel asks first (the converted files stay, with their Undo) and sends the run's
    cancel, which discards its progress."""

    songs = [tmp_path / f"{number}.wav" for number in range(4)]
    service = _Service([_item(song) for song in songs])
    running = _run(
        "running",
        progress={"percent": 50, "done": 2, "total": 4, "unit_name": "files"},
        controls={"pause": True, "cancel": True, "resume": False},
    )
    service.runs = [running]
    cancelled: list[str] = []

    def cancel(run_id: str) -> dict[str, Any]:
        cancelled.append(run_id)
        return _run("cancelled", result=_converted(*songs[:2]))

    service.cancel_operation_run = cancel  # type: ignore[attr-defined]
    page = _page(qtbot, service, *songs)
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(page.cancel_button.isEnabled)
    assert not page.continue_button.isVisible() and page.pause_button.isVisible()
    with answer_with(cancel=False) as asked:
        page.cancel_button.click()
    assert cancelled == []
    question = asked[0]
    assert "2 of 4 files done" in question.text and "is discarded" in question.text
    assert "stay written" in question.detail and "Undo" in question.detail
    with answer_with(cancel=True):
        page.cancel_button.click()
    qtbot.waitUntil(lambda: cancelled == [RUN] and page.outcome.isVisible())
    assert page.outcome.message_label.text() == (
        "Cancelled. Converted 2 files to FLAC, level 8. 2 files were not reached."
    )
    assert page.undo_button.text() == "Undo 2 conversions…"
    page.shutdown()


def test_a_paused_conversion_locks_the_recipe_until_it_goes_on_or_is_cancelled(
    qtbot: Any, tmp_path: Path
) -> None:
    song = tmp_path / "Lantern Song.wav"
    service = _Service([_item(song)])
    service.runs = [_run("paused", progress={"done": 0, "total": 1})]
    page = _page(qtbot, service, song)
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(page.continue_button.isVisible)
    assert not page.recipe.isEnabled() and not page.plan_button.isEnabled()
    assert "Continue or cancel the paused conversion first." in page.bar.why_label.text()
    # Tools opens the page again for other tracks: the paused conversion stays.
    page.open_selection((tmp_path / "Other.wav",), UserSettings())
    assert page.continue_button.isVisible() and page._selected == (song,)

    service.resume_operation_run = lambda _run_id: _run(  # type: ignore[attr-defined]
        "completed", result=_converted(song)
    )
    page.continue_button.click()
    qtbot.waitUntil(lambda: _cells(page, 3) == ["Converted"])
    assert page.recipe.isEnabled()
    page.shutdown()


# Undo ---------------------------------------------------------------------------------------------


def _done_page(
    qtbot: Any, service: _Service, songs: list[Path], asked: list[Any]
) -> FormatConversionPage:
    service.runs = [_run("completed", result=_converted(*songs))]
    page = _page(qtbot, service, *songs, confirm=lambda _parent, spec: not bool(asked.append(spec)))
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(page.undo_button.isEnabled)
    return page


def test_undo_lists_the_files_and_takes_back_the_newest_first(qtbot: Any, tmp_path: Path) -> None:
    songs = [tmp_path / f"{name}.wav" for name in ("Shoreline", "Cinder", "Tidewater")]
    service = _Service([_item(song, retire_source=song is songs[0]) for song in songs])
    asked: list[Any] = []
    page = _done_page(qtbot, service, songs, asked)
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))

    def undo(operation: str) -> dict[str, Any]:
        if operation == f"{2:032x}":
            raise ValueError("The file changed")
        return {"state": "UNDONE"}

    service.undo = undo
    page.undo_button.click()
    _idle(qtbot, page)

    spec = asked[-1]
    assert spec.title == "Undo 3 conversions?"
    assert "1 original comes back" in spec.summary and "2 new files go" in spec.summary
    assert spec.confirm_label == "Undo 3 conversions"
    made = [song.with_suffix(".flac") for song in songs]
    ends = [str(Path(tmp_path.name, new.name)) for new in made]
    assert [row.before for row in spec.rows] == ends
    assert [row.tooltip for row in spec.rows] == [
        f"{made[0]} → {songs[0]}",
        *(str(new) for new in made[1:]),
    ]
    order = [arguments["operation_id"] for arguments in service.asked(UNDO)]
    assert order == [f"{number:032x}" for number in (3, 2, 1)]
    assert _cells(page, 3) == ["Undone", "Converted", "Undone"]
    assert page.outcome.message_label.text() == (
        "2 conversions undone. 1 could not be undone: The file changed."
    )
    assert page.undo_button.text() == "Undo 1 conversion…"
    assert wrote == [True]
    page.shutdown()


def test_a_new_file_that_stays_after_an_undo_is_named(qtbot: Any, tmp_path: Path) -> None:
    """The page said "3 conversions undone." in green, and one song was there twice."""

    songs = [tmp_path / f"{name}.wav" for name in ("Shoreline", "Cinder", "Marble")]
    service = _Service([_item(song) for song in songs])
    page = _done_page(qtbot, service, songs, [])
    answers = [
        {"state": "UNDONE"},
        {"state": "UNDONE", "new_file_missed": True, "new_file": None},
        {
            "state": "UNDONE",
            "new_file_missed": True,
            "new_file": str(tmp_path / "Shoreline (live).flac"),
        },
    ]
    service.undo = lambda _operation: answers.pop(0)
    page.undo_button.click()
    _idle(qtbot, page)
    assert page.outcome.message_label.text() == (
        "3 conversions undone. 1 new file has another name now and stays: Shoreline (live).flac. "
        "1 new file was not at its place. If it has another name now, the song is there twice."
    )
    assert page.outcome.tone == "neutral"  # and not green
    page.shutdown()


def test_one_file_can_be_undone_from_its_details(qtbot: Any, tmp_path: Path) -> None:
    songs = [tmp_path / f"{name}.wav" for name in ("Shoreline", "Cinder")]
    service = _Service([_item(song) for song in songs])
    page = _done_page(qtbot, service, songs, [])
    page.files.selectRow(1)
    page._undo_one()
    _idle(qtbot, page)
    assert service.asked(UNDO) == [{"operation_id": f"{2:032x}"}]
    assert _cells(page, 3) == ["Converted", "Undone"]
    page.shutdown()


@pytest.mark.parametrize("state", ["STAGED", "RECOVERY_REQUIRED", "UNDO_STARTED", "UNDO_FAILED"])
def test_a_file_that_stopped_in_the_middle_says_where_its_original_is(
    qtbot: Any, tmp_path: Path, state: str
) -> None:
    """Never "Converted", whatever stopped it: the drive went away, or its Undo did not finish."""

    told = f'Neither file is at its place. The original is at "{tmp_path / "Recovery" / "a.wav"}".'
    song = tmp_path / "Shoreline.wav"
    service = _Service([_item(song, retire_source=True)])
    service.runs = [_run("completed", result=_converted(song, state=state, message=told))]
    page = _page(qtbot, service, song)
    _plan(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert "Converted" not in _cells(page, 3)[0]
    assert "Converted" not in page.outcome.message_label.text()
    assert told in why(page.files.selected() or page._rows[0]).text

    # An Undo that stops again leaves the row as it is, and one that puts it back says so.
    answers = [ValueError(told), {"state": "FAILED", "message": "The original is at its place."}]

    def undo(_operation: str) -> dict[str, Any]:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    service.undo = undo
    for back in (False, True):
        page.undo_button.click()
        _idle(qtbot, page)
        assert _cells(page, 3)[0].startswith("Not converted") is back
        assert ("Converted" in _cells(page, 3)[0]) is False
    assert not page.undo_button.isVisible()
    page.shutdown()


def test_an_undo_without_an_answer_stops_and_points_to_activity(qtbot: Any, tmp_path: Path) -> None:
    songs = [tmp_path / f"{number}.wav" for number in range(3)]
    service = _Service([_item(song) for song in songs])
    page = _done_page(qtbot, service, songs, [])

    def lost(_operation: str) -> dict[str, Any]:
        raise DesktopServerDisconnected("No answer")

    service.undo = lost
    page.undo_button.click()
    _idle(qtbot, page)
    assert len(service.asked(UNDO)) == 1
    text = page.outcome.message_label.text()
    assert text == "The Undo stopped: No answer. Activity shows which files are undone."
    asked: list[bool] = []
    page.activity_requested.connect(lambda: asked.append(True))
    page.outcome.buttons[0].click()
    assert asked == [True]
    page.shutdown()


# Using it -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("scope, extra", [("library", True), ("library", False), ("paths", True)])
def test_reopening_one_song_discards_a_plan_for_other_files_or_scope(
    qtbot: Any, tmp_path: Path, scope: str, extra: bool
) -> None:
    song = tmp_path / "Lantern Song.wav"
    items = [_item(song)]
    if extra:
        items.append(_item(tmp_path / "Rain.wav"))
    page = _page(qtbot, _Service(items, wav=len(items)), song)
    _choose(page.scope_kind, scope)
    _idle(qtbot, page)
    _plan(qtbot, page)
    assert page.write_button.isEnabled()
    page.open_selection((song,), UserSettings())
    _idle(qtbot, page)
    assert page.scope_kind.currentData() == "paths"
    assert not page.files.isVisible() and not page.write_button.isEnabled()
    page.shutdown()


def test_the_same_tracks_keep_their_plan_and_others_start_anew(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Lantern Song.wav"
    page = _page(qtbot, _Service([_item(song)]), song)
    _plan(qtbot, page)
    page.open_selection((song,), UserSettings())
    assert _cells(page, 0) == ["Lantern Song.wav"] and page.write_button.isEnabled()
    page.open_selection((tmp_path / "Other.wav",), UserSettings())
    assert not page.files.isVisible() and not page.write_button.isEnabled()
    page.shutdown()


def test_every_choice_has_a_name_for_a_screen_reader(qtbot: Any) -> None:
    page = _page(qtbot, _Service([], wav=2))
    panel = page.recipe
    for widget in (
        panel.what.scope_kind,
        panel.what.album,
        panel.what.album_artist,
        panel.what.folder,
        panel.into.target,
        panel.into.preset,
        panel.into.quality,
        panel.into.bitrate,
        panel.into.rate,
        panel.into.bits,
        panel.where.location,
        panel.where.output,
        panel.where.by_album,
        panel.where.cover_cap,
        page.files,
    ):
        assert widget.accessibleName()
    assert panel.what.kinds.buttons["wav"].accessibleName() == "WAV, 2"
    # Enter plans nothing and converts nothing: every button here is a plain one.
    assert not page.write_button.isDefault() and not page.write_button.autoDefault()
    assert panel.sentence.textInteractionFlags() == Qt.TextInteractionFlag.LinksAccessibleByMouse
    page.shutdown()


def test_plan_does_not_stop_a_folder_count(qtbot: Any, tmp_path: Path) -> None:
    release = Event()

    class Slow(_Service):
        def invoke(self, operation: str, arguments: Any, controls: Any = None) -> dict[str, Any]:
            if operation == COUNT and "folder" in arguments["request"]["scope"]:
                release.wait(5)
                if controls.hooks("items")["is_cancelled"]():
                    return {"cancelled": True}
            return super().invoke(operation, arguments, controls)

    page = _page(qtbot, Slow([], mp3=6, flac=1))
    _choose(page.scope_kind, "folder")
    page.recipe.what.folder.setText(str(tmp_path))
    page.recipe.what.folder.editingFinished.emit()
    page.plan_button.click()
    release.set()
    _idle(qtbot, page)
    assert page.recipe.counts == {".mp3": 6, ".flac": 1}
    page.shutdown()


def test_plan_is_in_the_bar_until_a_plan_can_be_used(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Air.wav"
    page = _page(qtbot, _Service([_item(song)]), song)
    assert page.bar.isAncestorOf(page.plan_button) and page.plan_button.isVisible()
    assert not page.write_button.isVisible()
    _plan(qtbot, page)
    assert page.write_button.isVisible()
    _choose(page.target, "mp3")
    assert not page.write_button.isVisible()
    assert page.plan_button.isVisible()
    page.shutdown()


def test_copies_show_the_difference_and_keep_the_originals(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Air.wav"
    root = tmp_path / "Player"
    new = root / "Wind" / "Air.mp3"
    asked: list[Any] = []
    service = _Service([_item(song, target=str(new), quality_loss="lossy")])
    page = _page(qtbot, service, song, confirm=lambda _, spec: bool(asked.append(spec)))
    _choose(page.target, "mp3")
    _choose(page.location, "export_only")
    page.output.setText(str(root))
    _plan(qtbot, page)
    page.write_button.click()
    assert asked[0].summary.count("originals") == 1
    assert _cells(page, 3) == ["Lossy copy"]
    assert not asked[0].problems
    assert "The copies are smaller and lossy. Your originals stay as they are." in asked[0].summary
    assert _cells(page, 1) == [str(Path("Wind", "Air.mp3"))]
    assert page.files.model().index(0, 1).data(Qt.ItemDataRole.ToolTipRole) == str(new)
    preset = page.recipe.into.preset
    assert preset.itemText(preset.findData("v0")) == "Very good, about 245 kbit/s (V0)"
    page.shutdown()


def test_result_opens_the_files_and_counts_only_finished_bytes(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Blue.wav"
    skip = tmp_path / "Quiet.wav"
    service = _Service(
        [
            _item(song, source_identity={"size_bytes": 8600000}),
            _item(skip, status="unavailable", reason="Missing"),
        ]
    )
    result = _converted(song)
    result["items"][0]["size_bytes"] = 1200000
    service.runs = [_run("completed", result=result)]
    page = _page(qtbot, service, song, skip)
    _plan(qtbot, page)
    page.write_button.click()
    _idle(qtbot, page)
    text = page.outcome.message_label.text()
    assert "New copies take up 1.2 MB. Originals kept." in text and "left out" in text
    assert not page.recipe.what.isVisible() and page.files.isVisible()
    page.recipe.change_button.click()
    assert page.recipe.what.isVisible()
    page.shutdown()


def test_conversion_speaks_of_the_same_choices_as_other_tools(qtbot: Any) -> None:
    page = _page(qtbot, _Service([]))
    box = page.scope_kind
    assert [box.itemText(i) for i in range(box.count())] == [
        "The whole library",
        "Selected in Library",
        "An album",
        "A folder",
    ]
    page.shutdown()


def test_repair_is_in_reach_and_windows_details_are_private(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Wind.mp3"
    service = _Service(
        [_item(song, status="unreadable", reason="This file is damaged. Try Repair files first.")]
    )
    page = _page(qtbot, service, song)
    _plan(qtbot, page)
    assert page.repair_button.isVisible()
    with qtbot.waitSignal(page.repair_requested):
        page.repair_button.click()
    row = plan_row(_item(song, status="unreadable", reason="[WinError 5] .convert-secret"))
    assert "WinError" not in row.why and ".convert" not in row.why
    page.shutdown()


def test_conversion_only_repeats_the_chosen_quality_on_request(qtbot: Any, tmp_path: Path) -> None:
    song = tmp_path / "Air.flac"
    service = _Service([_item(song)])
    page = _page(qtbot, service, song)
    _choose(page.location, "replace")
    _plan(qtbot, page)
    assert not service.asked(PLAN)[0]["request"].get("convert_matching")
    page.recipe.into.convert_matching.click()
    assert "stay as they are" not in page.recipe.into.matching_note.text()
    assert not page.write_button.isEnabled()
    _plan(qtbot, page)
    assert service.asked(PLAN)[1]["request"]["convert_matching"] is True
    page.shutdown()
