"""0.9.8: the Artist names tool counts, confirms and runs the lookup of names in your alphabet,
and shows where a converted name came from. Synthetic names only; no Qt window."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from beatneat.ui.artist_names_tool import READY, Artist, artist_row
from beatneat.ui.tool_catalog import ALPHABET_LOOKUP, ArtistNamesTool
from beatneat.ui.tool_run import ToolRow

URL = "https://musicbrainz.org/artist/22222222-2222-4222-8222-222222222222/aliases"


class _Service:
    def __init__(self, count: dict[str, Any]) -> None:
        self.count = count
        self.calls: list[tuple[str, dict[str, Any], Any]] = []

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, arguments, controls))
        if "confirmation_id" not in arguments:
            return self.count
        controls.hooks("items")["progress"](1, 1, "Looking up names in your alphabet")
        return {"message": "Looked up one artist.", "looked_up": 1, "without_name": []}


def test_the_lookup_is_counted_confirmed_and_reports_progress() -> None:
    tool = ArtistNamesTool()
    (action,) = [action for action in tool.actions if action.key == "alphabet_lookup"]
    assert action.writes == "change" and not action.needs_row
    service = _Service(
        {
            "confirmation_id": "alphabet-lookup:synthetic",
            "missing": 2,
            "message": "BeatNeat looks up 2 artists.",
            "without_name": [{"name": "Белая Сова", "musicbrainz_url": URL}],
        }
    )
    preview = tool.run_action(service, "alphabet_lookup", (), {})
    assert preview.spec is not None and preview.spec.kind == "change"  # type: ignore[union-attr]
    assert preview.spec.eyebrow == "Reads only"
    assert preview.count == 2 and preview.context == "alphabet-lookup:synthetic"  # type: ignore[union-attr]
    assert any(URL in line for line in preview.lines)  # type: ignore[union-attr]
    steps: list[tuple[int, int, str]] = []
    outcome = tool.apply_action(
        service, "alphabet_lookup", preview, lambda *step: steps.append(step)
    )  # type: ignore[arg-type]
    assert outcome.message == "Looked up one artist." and outcome.count == 1
    assert [call[:2] for call in service.calls] == [
        (ALPHABET_LOOKUP, {}),
        (ALPHABET_LOOKUP, {"confirmation_id": "alphabet-lookup:synthetic"}),
    ]
    assert steps == [(1, 1, "Looking up names in your alphabet")]


def test_nothing_to_look_up_asks_nothing() -> None:
    service = _Service({"confirmation_id": None, "missing": 0, "message": "Nothing to look up."})
    preview = ArtistNamesTool().run_action(service, "alphabet_lookup", (), {})
    assert preview.spec is None and preview.message == "Nothing to look up."  # type: ignore[union-attr]


def _row(item: dict[str, Any]) -> ToolRow:
    return artist_row(Artist({"identity_id": "k:one", "key": "one", "status": "ok", **item}, READY))


def test_a_converted_name_shows_its_source_and_original() -> None:
    (look_for,) = [spec for spec in ArtistNamesTool.filters if spec.key == "artist_class"]
    assert ("Written in another alphabet", "alphabet") in look_for.choices
    message = "MusicBrainz names this artist Tikhiy Lis in en."
    row = _row(
        {
            "canonical": "Tikhiy Lis",
            "canonical_source": "alphabet",
            "alphabet": {
                "status": "in_your_alphabet",
                "original": "Тихий Лис",
                "message": message,
                "musicbrainz_url": URL,
            },
        }
    )
    assert row.cells[2] == "Your alphabet"
    why = ArtistNamesTool().why(row)
    assert ("Your alphabet", message) in why.facts
    # Where it came from, for the person who wants to look it up.
    assert [value for _name, value in why.technical] == ["Тихий Лис", URL]


def test_a_kept_name_names_the_songs_that_keep_it() -> None:
    paths = [r"C:\Music\Namesake\Other One.mp3", r"C:\Music\Namesake\Other Two.mp3"]
    alphabet = {
        "status": "name_taken",
        "original": "Тихий Лис",
        "name": "Tikhiy Lis",
        "message": "Kept: another artist may use the name.",
        "blocking": {"files": 3, "paths": paths},
    }
    item = {
        "identity_id": "k:one",
        "key": "one",
        "canonical": "Тихий Лис",
        "canonical_source": "majority",
        "status": "ok",
        "classes": [],
        "alphabet": alphabet,
    }

    class Service:
        def audit_artist_names(self, **_kwargs: Any) -> dict[str, Any]:
            return {"items": [item]}

    tool = ArtistNamesTool()
    (row,) = tool.audit(Service(), lambda *_args: None, lambda: False).rows
    why = tool.why(row)
    assert why.note == "3 songs keep this name. Show in Library lists them."
    assert ("Your alphabet", "Kept: another artist may use the name.") in why.facts
    # Show in Library and the row's track menu open exactly those songs.
    assert tool.row_paths(row) == tuple(Path(path) for path in paths)
    assert tool.row_paths(_row({"canonical": "Other"})) == ()


def test_the_lookup_runs_on_the_server_that_holds_writing() -> None:
    from beatneat.automation.desktop_server import LONG_PREVIEW_TIMEOUT_SECONDS
    from beatneat.ui.album_picture_undo import PictureControls
    from beatneat.ui.tool_server_service import ToolServerService

    calls: list[tuple[str, Any, Any]] = []

    class Server:
        def call(self, operation: str, arguments: Any, timeout: float | None = None) -> Any:
            calls.append(("call", operation, timeout))
            return {"confirmation_id": "a" * 64, "missing": 1}

        def run_operation(self, operation: str, arguments: Any, **kwargs: Any) -> Any:
            calls.append(("run", operation, sorted(kwargs)))
            kwargs["progress"](1, 1, "Looking up names in your alphabet")
            return {"looked_up": 1}

        def submit(self, operation: str, arguments: Any) -> Any:
            calls.append(("submit", operation, None))
            return {"run_id": "run"}

    steps: list[tuple[int, int, str]] = []
    tools = ToolServerService(object(), Server())  # type: ignore[arg-type]
    assert tools.invoke(ALPHABET_LOOKUP, {})["missing"] == 1
    tools.invoke(
        ALPHABET_LOOKUP,
        {"confirmation_id": "a" * 64},
        controls=PictureControls(lambda *step: steps.append(step)),
    )
    tools.submit_operation_run(ALPHABET_LOOKUP, {"confirmation_id": "a" * 64})
    assert calls == [
        ("call", ALPHABET_LOOKUP, LONG_PREVIEW_TIMEOUT_SECONDS),
        ("run", ALPHABET_LOOKUP, ["control", "progress"]),
        ("submit", ALPHABET_LOOKUP, None),
    ]
    assert steps == [(1, 1, "Looking up names in your alphabet")]


def _plan(**playlists: Any) -> SimpleNamespace:
    """A service whose preview moves one song."""

    source, target = r"C:\Music\Old\Song.mp3", r"C:\Music\New\Song.mp3"
    plan = {
        "files": [{"path": source, "target_path": target, "changes": []}],
        "confirmation_id": "synthetic",
        "rename_count": 1,
        **playlists,
    }
    return SimpleNamespace(preview_artist_name_unify=lambda **_request: plan)


def test_the_confirmation_lists_the_playlist_lines_that_follow() -> None:
    row = ToolRow("k:synthetic", ("Synthetic",), {})
    mix = str(Path("Music", "Lists", "Mix.m3u8"))
    lines = [
        {"line": 2, "before": "../Old/Song.mp3", "after": "../New/Song.mp3"},
        {"line": 5, "before": "../Old/Song.mp3", "after": "../New/Song.mp3"},
    ]
    service = _plan(
        playlist_changes=[{"path": mix, "line_count": 2, "lines": lines}],
        playlist_line_count=2,
        playlist_warning="1 local playlist can't be updated.",
    )
    spec = ArtistNamesTool().preview(service, [row]).spec
    assert spec is not None
    listed = [item for item in spec.rows if item.kind == "playlists"]
    assert [(item.track, item.field, item.before, item.after) for item in listed] == [
        ("Mix.m3u8", f"Playlist line {line['line']}", line["before"], line["after"])
        for line in lines
    ]
    assert {item.tooltip for item in listed} == {mix}
    assert "2 local playlist lines follow the new names" in spec.summary
    assert any("local playlist" in step for step in spec.steps)
    assert "1 local playlist can't be updated." in spec.problems

    plain = ArtistNamesTool().preview(_plan(), [row]).spec
    assert plain is not None and "playlist" not in " ".join((plain.summary, *plain.steps))
