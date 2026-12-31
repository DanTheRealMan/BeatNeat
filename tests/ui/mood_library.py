"""Test helpers: a made-up Library with mood readings for the Mood tool's page (0.9.10).

``MoodRuns`` answers like the automation service: it reads, plans, writes, undoes and confirms on
songs in memory. ``many_songs`` makes as many songs as a speed test needs.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.ui.measuring_pages import FakeRuns, settle

from beatneat.automation.tempo_key_batch import TempoKeyScope
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.mood_songs import CORNERS

FOLDER = r"D:\Music\Hollow Pines\Tidewater"
_GROUPS = ("suggested", "to_confirm", "confirmed", "unknown", "tagged")


def song(
    title: str,
    energy: tuple[str | None, float | None] = (None, 0.6),
    feel: tuple[str | None, float | None] = (None, 0.6),
    *,
    mood: str | None = None,
    tag: str = "",
    artist: str = "Hollow Pines",
    outcome: str | None = None,
) -> dict[str, Any]:
    """One item of ``library.mood.readings``: ("Low", 0.88) is sure, (None, 0.6) is not."""

    read = outcome is None
    return {
        "track_id": abs(hash(title)) % 10**9 + 1 if read else None,
        "review_id": f"{abs(hash(title)) % 16**8:032x}" if read else None,
        "path": rf"{FOLDER}\{title}.mp3",
        "title": title,
        "artist": artist,
        "album": "Tidewater",
        "energy_raw": 0.4 if energy[0] == "High" else -0.4,
        "energy_band": energy[0],
        "energy_confidence": energy[1] if read else None,
        "confirmed_energy": None,
        "valence_raw": 0.4 if feel[0] == "Positive" else -0.4,
        "valence_band": feel[0],
        "valence_confidence": feel[1] if read else None,
        "confirmed_valence": None,
        "mood": mood,
        "mood_confidence": 0.9 if mood else 0.4,
        "mood_tag": tag or None,
        "outcome": outcome,
    }


def few_songs() -> list[dict[str, Any]]:
    """Two calm songs to fill, one calm without a suggestion, and one of every other kind."""

    return [
        song("Quiet Hours", ("Low", 0.88), ("Positive", 0.82), mood="Calm"),
        song("Lantern", ("Low", 0.81), ("Positive", 0.8), mood="Calm"),
        song("Tidewater", ("Low", 0.9), ("Positive", 0.85), mood="Melancholy"),
        song("Driftwood", ("Low", 0.83), ("Positive", 0.84)),
        song("Cinder", ("High", 0.86), (None, 0.61)),
        song("Copper Wire", ("High", 0.95), ("Negative", 0.9), mood="Tense"),
        song("Fieldnotes", (None, 0.55), (None, 0.7)),
        song("Paper Moons", ("High", 0.92), ("Positive", 0.81), mood="Upbeat", tag="my mood"),
        song("Short One", outcome="too_short_or_unknown"),
    ]


def many_songs(count: int, seed: int = 910) -> list[dict[str, Any]]:
    """Songs spread over the map as a measured Library is: most are sure of one side."""

    draw = random.Random(seed)

    def axis(low: str, high: str) -> tuple[str | None, float]:
        sure = min(0.999, max(0.4, draw.betavariate(5, 1.6)))
        return (draw.choice((low, high)) if sure >= 0.8 else None), sure

    made = []
    for number in range(count):
        energy, feel = axis("Low", "High"), axis("Negative", "Positive")
        corner = CORNERS.get((energy[0] or "", feel[0] or ""))
        mood = corner or draw.choice(("Upbeat", "Tense", "Calm", "Melancholy"))
        made.append(
            song(
                f"Song {number:06}",
                energy,
                feel,
                mood=mood if draw.random() < (0.7 if corner else 0.1) else None,
                tag="kept" if draw.random() < 0.1 else "",
                artist=f"Artist {number % 997}",
            )
            | {"track_id": number + 1, "review_id": f"{number + 1:032x}"}
            | {
                f"{axis}_raw": draw.choice((-0.4, 0.4))
                for axis, (band, _sure) in (("energy", energy), ("valence", feel))
                if band is None
            }
        )
    return made


class MoodRuns(FakeRuns):
    """See the module. ``refused`` leaves a song out of the plan, ``failing`` out of the write,
    ``unconfirmed`` out of confirming; each gives the reason."""

    session_factory: Any = None

    def __init__(self, songs: Iterable[dict[str, Any]]) -> None:
        self.songs = list(songs)
        super().__init__(total=len(self.songs))
        self.places = {item["path"]: at for at, item in enumerate(self.songs)}
        self.refused: dict[str, str] = {}
        self.failing: dict[str, str] = {}
        self.unconfirmed: dict[str, str] = {}
        self.written: dict[str, str] = {}
        self.plans: dict[str, dict[str, str]] = {}
        self.behind: list[str] = []
        # Each fill by its run: its files as ``library.mood.batch.writes`` tells them.
        self.fills: dict[str, list[dict[str, Any]]] = {}
        # The chosen files that no measurement reads, as ``library.mood.batch.plan`` tells them.
        self.missing: list[dict[str, str]] = []
        # Why a song can't be restored, by its path.
        self.stuck: dict[str, str] = {}
        self.after_page: Callable[[], None] = lambda: None
        self.answers |= {
            "library.mood.batch.plan": self._plan,
            "library.mood.readings": self._readings,
            "library.mood.batch.writes": self._writes,
            "review.mood.confirm": self._confirm,
            "review.mood.get": self._saved,
        }
        self.results |= {
            "library.mood.batch.preview": self._preview,
            "library.mood.batch.execute": self._execute,
            "library.mood.batch.undo": self._undo,
        }
        self.at_once |= set(self.results)

    def item(self, title: str) -> dict[str, Any]:
        return next(item for item in self.songs if item["title"] == title)

    def finish(self, run_id: str = "", status: str = "completed", **more: Any) -> None:
        super().finish(run_id, status, **more)
        run = self.runs[run_id or self.last]
        if run["operation"] == "library.mood.batch.execute":
            self.fills[run["run_id"]] = [
                {"path": item["path"], "operation_id": item["operation_id"], "undone": False}
                for item in run["result"]["items"]
                if item["status"] == "written"
            ]

    def _writes(self, asked: dict[str, Any]) -> dict[str, Any]:
        """As ``MoodFills``: from the journal, so every window and every later one gets it."""

        chosen = asked.get("run_id")
        if chosen is not None and chosen not in self.fills:
            raise ValueError("Choose the run that wrote the mood tags.")
        writes = []
        for number, (run_id, items) in enumerate(self.fills.items()):
            undone = sum(item["undone"] for item in items)
            first = next((item for item in items if not item["undone"]), items[0])["path"]
            if chosen == run_id or (
                chosen is None and not (asked.get("standing") and undone == len(items))
            ):
                writes.append(
                    {
                        "run_id": run_id,
                        "status": "completed",
                        "written_at": (
                            datetime(2026, 12, 20, 9, tzinfo=UTC) + timedelta(days=number)
                        ).isoformat(),
                        "written_count": len(items),
                        "undone_count": undone,
                        "standing_count": len(items) - undone,
                        "first_track": {
                            "path": first,
                            "title": self.songs[self.places[first]]["title"],
                        },
                    }
                )
        items = [dict(item) for item in self.fills[chosen]] if chosen is not None else None
        return {"writes": writes[::-1][: asked.get("limit", 10)], "items": items}

    def _plan(self, asked: dict[str, Any]) -> dict[str, Any]:
        TempoKeyScope.model_validate(asked["scope"])
        return {"total": len(self.songs)} | ({"not_measured": self.missing} if self.missing else {})

    @staticmethod
    def group(item: dict[str, Any]) -> str:
        if item["mood_tag"]:
            return "tagged"
        if item["mood"]:
            return "suggested"
        axes = [(item[f"{axis}_band"], item[f"confirmed_{axis}"]) for axis in ("energy", "valence")]
        if any(band and not confirmed for band, confirmed in axes):
            return "to_confirm"
        return "confirmed" if any(confirmed for _band, confirmed in axes) else "unknown"

    def _readings(self, asked: dict[str, Any]) -> dict[str, Any]:
        after, limit, wanted = asked.get("after", 0), asked["limit"], asked.get("group")
        items = []
        for at in range(after, len(self.songs)):
            group = self.group(self.songs[at])
            if wanted in (None, group):
                items.append(self.songs[at] | {"place": at + 1, "group": group})
                if len(items) > limit:
                    break
        counts = left_open = None
        if asked.get("include_counts", True):
            groups = [self.group(item) for item in self.songs]
            counts = {name: groups.count(name) for name in _GROUPS}
            unread = [item["outcome"] for item in self.songs if item["outcome"] is not None]
            unsure = len(groups) - len(unread) - groups.count("suggested") - groups.count("tagged")
            left_open = {
                "read": len(groups) - len(unread),
                "unread": {why: unread.count(why) for why in sorted(set(unread))},
                "without_mood": unsure,
            }
        more = len(items) > limit
        items = items[:limit]
        self.after_page()
        return {
            "items": items,
            "next_after": items[-1]["place"] if more else None,
            "counts": counts,
            "left_open": left_open,
        }

    def _preview(self, asked: dict[str, Any]) -> dict[str, Any]:
        items, ready = [], {}
        for path in asked["paths"]:
            item = self.songs[self.places[path]]
            reason = self.refused.get(path) or (
                "" if self.group(item) == "suggested" else "This song already has a mood tag."
            )
            if reason:
                items.append({"path": path, "status": "blocked", "message": reason})
            else:
                ready[path] = item["mood"]
                items.append({"path": path, "status": "ready", "proposed": {"mood": item["mood"]}})
        plan = f"plan-{len(self.plans) + 1}"
        self.plans[plan] = ready
        return {
            "confirmation_id": plan if ready else None,
            "items": items,
            "ready_count": len(ready),
            "total": len(items),
        }

    def _execute(self, asked: dict[str, Any]) -> dict[str, Any]:
        items = []
        for path, mood in self.plans.pop(asked["confirmation_id"]).items():
            if reason := self.failing.get(path):
                items.append({"path": path, "status": "blocked", "message": reason})
                continue
            self.songs[self.places[path]]["mood_tag"] = mood.lower()
            operation = f"operation-{sum(map(len, self.fills.values())) + len(items) + 1}"
            self.written[operation] = path
            items.append({"path": path, "status": "written", "operation_id": operation})
        return {"items": items, "written_count": len(items), "left_out_count": 0}

    def _undo(self, asked: dict[str, Any]) -> dict[str, Any]:
        """As ``MoodBatchWrite.undo``, with the same names in its result."""

        assert len(asked) == 1
        if "run_id" in asked:
            named = self.fills[asked["run_id"]]
        else:
            every = [item for items in self.fills.values() for item in items]
            named = [
                next(item for item in every if item["operation_id"] == operation)
                for operation in asked["operation_ids"]
            ]
        restored, already, left_out = [], [], []
        for item in reversed(named):
            path = item["path"]
            if item["undone"]:
                already.append(path)
            elif why := self.stuck.get(path):
                left_out.append({"path": path, "operation_id": item["operation_id"], "reason": why})
            else:
                self.undo_file(item)
                restored.append(path)
        return {
            "restored": restored,
            "already_undone": already,
            "already_undone_count": len(already),
            "left_out": left_out,
            "left_out_count": len(left_out),
            "library_behind": self.behind,
            "total": len(named),
        }

    def undo_file(self, item: dict[str, Any]) -> None:
        """One file, as Activity undoes it."""

        item["undone"] = True
        del self.written[item["operation_id"]]
        self.songs[self.places[item["path"]]]["mood_tag"] = None

    def _saved(self, asked: dict[str, Any]) -> dict[str, Any]:
        item = next(item for item in self.songs if item["track_id"] == asked["track_id"])
        return item | {"status": "measured"}

    def _confirm(self, asked: dict[str, Any]) -> dict[str, Any]:
        item = next(item for item in self.songs if item["track_id"] == asked["track_id"])
        if (reason := self.unconfirmed.get(item["path"])) is not None:
            raise ValueError(reason)
        if asked["review_id"] != item["review_id"]:
            raise ValueError("The mood reading changed.")
        for axis in ("energy", "valence"):
            if (choice := asked.get(axis)) is not None:
                item[f"confirmed_{axis}"] = None if choice == "Unknown" else choice
        item["review_id"] = f"{int(item['review_id'], 16) + 10**12:032x}"
        return {"review_id": item["review_id"], "track_id": item["track_id"]}


def mood_page(service: Any, *, confirm: Any = None, **options: Any) -> MoodPage:
    page = MoodPage(
        lambda: service,
        title="Mood",
        help_topic="mood",
        confirm=confirm or (lambda _parent, _spec: True),
        addon_available=options.pop("addon_available", lambda: True),
        **options,
    )
    page.resize(1180, 760)
    return page


def read(qtbot: Any, page: MoodPage) -> None:
    """Wait until the list and the map hold every reading."""

    settle(qtbot, page, lambda: not (page._songs_reader.busy or page._fills_reader.busy))
