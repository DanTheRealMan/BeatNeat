"""The Plex playlists page with a made-up service (0.9.9)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec

LATE = "a" * 32
MORNING = "b" * 32
RECIPES = [
    {
        "recipe_id": LATE,
        "name": "Late night",
        "playlist_key": "410",
        "rule": {
            "genre_branch": "Jazz",
            "energy": "Low",
            "bpm_min": 60,
            "bpm_max": 110,
            "order": "as_listed",
        },
    },
    {"recipe_id": MORNING, "name": "Morning walk", "rule": {"genre_branch": "Folk"}},
]
TARGETS = [
    {"rating_key": "410", "title": "Late night"},
    {"rating_key": "411", "title": "Sunday kitchen"},
]
_NAMES = (
    ("Lantern Song", "Mara Quill"),
    ("Slow Harbor", "The Paper Kites Club"),
    ("Tidewater", "Mara Quill"),
    ("Window Seat", "Iris Vale"),
    ("Blue Oak", "Wide Sky"),
    ("Cinder", "Mara Quill"),
    ("Night Ferry", "Low Tide Radio"),
    ("River Dock", "Wide Sky"),
    ("Orchard Gate", "Glass Orchard"),
    ("Brass and Rain", "Iris Vale"),
    ("Pier Lights", "Low Tide Radio"),
    ("Quiet Engine", "Wide Sky"),
)


def song(number: int, **more: Any) -> dict[str, Any]:
    title, artist = _NAMES[number % len(_NAMES)]
    if number >= len(_NAMES):
        title = f"{title} {number}"
    return {"rating_key": str(100 + number), "title": title, "artist": artist, **more}


BEFORE = [song(number) for number in (0, 1, 2, 3, 4, 5, 6, 7)]
# Two leave (1, 5), two arrive (8, 9), one moves up (7).
AFTER = [song(number) for number in (0, 7, 2, 3, 8, 4, 6, 9)]


def change(
    number: int, *, state: str = "EDITED", recipe: str | None = LATE, **started: Any
) -> dict[str, Any]:
    recovery = {"EDITED": ["undo"], "UNDONE": [], "ABANDONED": []}.get(state, ["undo", "keep"])
    return {
        "id": f"{number:032x}",
        "state": state,
        "updated_at": f"2026-01-{number:02d}T10:00:00+00:00",
        "recovery": recovery,
        "started": {
            "recipe_id": recipe,
            "title": "Late night" if recipe == LATE else "Sunday kitchen",
            "before_order": ["1"] * 48,
            "after_order": ["1"] * 47,
            **started,
        },
    }


class PlaylistService:
    """Lists, previews and changes synthetic playlists. Every call is kept in ``calls``."""

    def __init__(self, **answers: Any) -> None:
        self.recipes = [dict(recipe) for recipe in RECIPES]
        self.targets = [dict(target) for target in TARGETS]
        self.changes: list[dict[str, Any]] = [change(3), change(2, state="UNDONE")]
        # What only a recipe's own list still holds.
        self.older: list[dict[str, Any]] = []
        self.before = list(BEFORE)
        self.after = list(AFTER)
        self.report: dict[str, Any] = {}
        self.listing: dict[str, Any] = {"decades": [1980, 1990], "file_destination_available": True}
        self.errors: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.on_call: Callable[[str, dict[str, Any]], None] | None = None
        self.writes_allowed = True
        self.operation_runs = SimpleNamespace(background=False, stop=lambda: None)
        for name, value in answers.items():
            assert hasattr(self, name), name
            setattr(self, name, value)

    def derived_writes_allowed(self) -> bool:
        return self.writes_allowed

    def named(self, operation: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.calls if name.endswith(operation)]

    @property
    def writes(self) -> list[str]:
        """Every call that stores or changes something, by the last word of its name."""

        return [
            name.rsplit(".", 1)[1]
            for name, arguments in self.calls
            if name.rsplit(".", 1)[1] in {"save", "execute", "undo", "delete"}
            or (name.endswith(".preview") and "recipe" not in arguments)
        ]

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        self.controls = controls
        if self.on_call is not None:
            self.on_call(operation, arguments)
        step = operation.rsplit(".", 1)[1]
        if operation.endswith("delete.preview"):
            step = "delete_preview"
        if step in self.errors:
            raise ValueError(self.errors[step])
        return cast("dict[str, Any]", getattr(self, f"_{step}")(arguments))

    def _list(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if recipe_id := arguments.get("recipe_id"):
            own = [item for item in self.older if item["started"]["recipe_id"] == recipe_id]
            return {"recipes": [], "changes": own}
        return {
            "recipes": [dict(recipe) for recipe in self.recipes],
            "targets": self.targets,
            "changes": list(self.changes),
            **self.listing,
        }

    def _preview(self, arguments: dict[str, Any]) -> dict[str, Any]:
        data = arguments.get("recipe") or next(
            recipe for recipe in self.recipes if recipe["recipe_id"] == arguments["recipe_id"]
        )
        creating = not data.get("playlist_key") and not data.get("file_path")
        titles = {target["rating_key"]: target["title"] for target in self.targets}
        before = [] if creating else self.before
        return {
            "status": "unchanged" if before == self.after else "ready",
            "mode": "create" if creating else "replace",
            "name": titles.get(data.get("playlist_key"), data["name"]),
            "playlist_key": data.get("playlist_key"),
            "match_count": len(self.after),
            "unindexed": 0,
            "before": before,
            "after": self.after,
            "confirmation_id": None if "recipe" in arguments else "synthetic-confirmation",
            **({"file_path": data["file_path"]} if data.get("file_path") else {}),
            **self.report,
        }

    def _save(self, arguments: dict[str, Any]) -> dict[str, Any]:
        recipe_id = arguments["recipe_id"] or "c" * 32
        saved = {"recipe_id": recipe_id, **arguments["recipe"]}
        self.recipes = [item for item in self.recipes if item["recipe_id"] != recipe_id]
        self.recipes.append(saved)
        return saved

    def _execute(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        self.changes.insert(0, change(9))
        return {
            "status": "applied",
            "change_id": change(9)["id"],
            "playlist_key": "410",
            "tracks": len(self.after),
        }

    def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments.get("mode") == "preview_keep":
            return {**arguments, "status": "confirm_keep", "confirmation_id": "keep-confirmation"}
        done = "kept" if arguments.get("mode") == "keep" else "undone"
        for item in self.changes:
            if item["id"] == arguments["change_id"]:
                item["state"] = "ABANDONED" if done == "kept" else "UNDONE"
                item["recovery"] = []
        return {"status": done, "change_id": arguments["change_id"]}

    def _delete_preview(self, arguments: dict[str, Any]) -> dict[str, Any]:
        name = next(r["name"] for r in self.recipes if r["recipe_id"] == arguments["recipe_id"])
        return {**arguments, "name": name, "confirmation_id": "delete-confirmation"}

    def _delete(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.recipes = [r for r in self.recipes if r["recipe_id"] != arguments["recipe_id"]]
        return {"recipe_id": arguments["recipe_id"]}

    def _read(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        return self._get({})

    def _get(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": "run-1",
            "status": "running",
            "progress": {"done": 2, "total": 8, "percent": 25, "eta_seconds": 40},
            "controls": {"pause": True, "cancel": True, "resume": False},
        }

    def _pause(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {**self._get({}), "status": "paused", "controls": {"resume": True, "cancel": True}}

    _resume = _get

    def _cancel(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {"run_id": "run-1", "status": "cancelled", "controls": {}}


def playlist_page(
    qtbot: Any,
    service: PlaylistService,
    *,
    answer: Callable[[WriteConfirmationSpec], bool] | bool = True,
    leave: Callable[[str, str], str] = lambda _name, _why: "drop",
    size: tuple[int, int] = (1200, 800),
    paths: tuple[Path, ...] = (),
    **options: Any,
) -> tuple[PlexPlaylistsDialog, list[WriteConfirmationSpec]]:
    """Open the page and wait for its first read. ``answer`` answers every confirmation, and
    ``leave`` the question about edits that are not saved."""

    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return answer(spec) if callable(answer) else answer

    page = PlexPlaylistsDialog(
        cast("Any", lambda: service),
        paths=paths,
        confirm=confirm,
        leave=lambda _page, name, why: leave(name, why),
        live_delay=options.pop("live_delay", 0),
        **options,
    )
    qtbot.addWidget(page)
    page.resize(*size)
    page.show()
    settle(qtbot, page)
    return page, asked


def settle(qtbot: Any, page: PlexPlaylistsDialog) -> None:
    """Wait until every started step, preview and re-read has ended."""

    def still() -> bool:
        return (
            page.available
            and not page._runner.busy
            and not page._live.busy
            and not page._live_timer.isActive()
        )

    for _ in range(3):
        qtbot.waitUntil(still, timeout=10_000)
        qtbot.wait(5)
    qtbot.waitUntil(still, timeout=10_000)
