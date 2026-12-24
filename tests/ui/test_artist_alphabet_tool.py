"""0.9.8: the Artist names tool counts, confirms and runs the lookup of names in your alphabet,
and shows where a converted name came from. Synthetic names only; no Qt window."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.ui.tool_catalog import ALPHABET_LOOKUP, ArtistNamesTool
from beatneat.ui.tool_details import CLASS_FILTERS, SOURCE_LABELS, identity_details_text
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


def test_a_converted_name_shows_its_source_and_original() -> None:
    assert SOURCE_LABELS["alphabet"] == "Your alphabet (MusicBrainz)"
    assert ("Written in another alphabet", "alphabet") in CLASS_FILTERS
    text = identity_details_text(
        {
            "canonical": "Tikhiy Lis",
            "canonical_source": "alphabet",
            "alphabet": {
                "status": "in_your_alphabet",
                "original": "Тихий Лис",
                "message": "MusicBrainz names this artist Tikhiy Lis in en.",
                "musicbrainz_url": URL,
            },
        }
    )
    assert "Your alphabet: MusicBrainz names this artist Tikhiy Lis in en." in text
    assert "Original: 'Тихий Лис'." in text and URL in text


def test_a_kept_name_names_the_songs_that_keep_it() -> None:
    paths = [r"C:\Music\Namesake\Other One.mp3", r"C:\Music\Namesake\Other Two.mp3"]
    payload = {
        "canonical": "Тихий Лис",
        "canonical_source": "majority",
        "alphabet": {
            "status": "name_taken",
            "original": "Тихий Лис",
            "name": "Tikhiy Lis",
            "message": "Kept: another artist may use the name.",
            "blocking": {"files": 3, "paths": paths},
        },
    }
    text = identity_details_text(payload)
    assert "The name stays because of 3 songs (right-click the row to open them):" in text
    assert all(path in text for path in paths) and "…" in text
    # The row's track menu opens exactly those songs.
    row = ToolRow("k:тихийлис", ("Тихий Лис",), "", payload=payload)
    assert ArtistNamesTool().row_paths(row) == tuple(Path(path) for path in paths)
    assert ArtistNamesTool().row_paths(ToolRow("k:other", ("Other",), "", payload={})) == ()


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
