"""What the page Trim song starts and ends works with, without a widget (0.9.1).

* :class:`SongTrimmer` is the part of BeatNeat that cuts songs, as the page needs it: show what a
  cut does, do it, and put it back. :class:`ServiceTrimmer` is the real one, the operations
  ``audio.trim.preview``, ``audio.trim.execute`` and ``audio.trim.undo``. A confirmation is good for
  one trim, so each one has a preview of its own.
* :class:`CutBook` remembers the cuts a person moved, and the songs chosen to be trimmed though
  they are to be compared first, until the page closes. It makes the request for a finding.
* :class:`TrimMarks` are the songs marked for the next trim.
* :func:`unfinished_trims` says what became of the songs of a trim that did not finish, from the
  journal and in Activity's words.
* :func:`read_levels` reads the sound the page draws.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from os.path import normcase
from pathlib import Path
from typing import Any, Final, Protocol

from beatneat.application.audio_trim import KIND
from beatneat.audio.edge_audio import read_whole
from beatneat.automation.desktop_server import DesktopServerRefused
from beatneat.domain.trim_plan import MINIMUM_KEPT_SECONDS
from beatneat.ui.album_picture_undo import PictureControls
from beatneat.ui.tool_server_service import (
    ToolServerService,
    ToolService,
    continue_run,
    start_run,
)
from beatneat.ui.trim_waveform import Side

FIND: Final = "audio.trim.find"
FINDINGS: Final = "audio.trim.findings"
DISMISS: Final = "audio.trim.dismiss"
PREVIEW: Final = "audio.trim.preview"
EXECUTE: Final = "audio.trim.execute"
UNDO: Final = "audio.trim.undo"
# Read one page of events at a time.
_JOURNAL_ENTRIES: Final = 1_000
# The findings that :func:`sure_songs` reads at once.
_SONGS_AT_ONCE: Final = 500

type Document = dict[str, Any]
type Finding = Mapping[str, Any]


def only_compared(item: Finding) -> bool:
    """Two copies to compare, and nothing to cut."""

    return item["offer"] == "compare" and not (item["start_reason"] or item["end_reason"])


class SongTrimmer(Protocol):
    """What cuts songs. Every call may take long: the page makes them away from its window."""

    def preview(
        self, requests: Sequence[Document], controls: PictureControls | None = None
    ) -> Document:
        """What each cut does; ``confirmation_id`` is None when none can be done. ``controls``
        follow it song by song and can stop it (then the answer is ``cancelled``)."""

    def trim(
        self, requests: Sequence[Document], confirmation_id: str, paused_run: str = ""
    ) -> Document:
        """Start trimming the previewed songs, or go on with the paused run of them; answers the
        operation run that does it."""

    def undo(self, run_ids: Sequence[str], controls: PictureControls | None = None) -> Document:
        """Put the songs of one trim back as they were: one journal run, or one for each part of
        a trim that was paused. A stop leaves the songs after it trimmed."""


class ServiceTrimmer:
    """:class:`SongTrimmer` with the service's own operations, here or through the server."""

    def __init__(self, service: ToolService) -> None:
        self._service = service

    def preview(
        self, requests: Sequence[Document], controls: PictureControls | None = None
    ) -> Document:
        return self._writable().invoke(PREVIEW, {"requests": list(requests)}, controls=controls)

    def trim(
        self, requests: Sequence[Document], confirmation_id: str, paused_run: str = ""
    ) -> Document:
        arguments = {"requests": list(requests), "confirmation_id": confirmation_id}
        service = self._writable()
        if paused_run:
            return continue_run(service, paused_run, arguments)
        return start_run(service, EXECUTE, arguments)

    def undo(self, run_ids: Sequence[str], controls: PictureControls | None = None) -> Document:
        service = self._writable()
        results: list[Any] = []
        for run_id in run_ids:
            undone = service.invoke(UNDO, {"run_id": run_id}, controls=controls)
            results.extend(undone.get("results") or ())
            if undone.get("cancelled"):
                return {"results": results, "cancelled": True}
        return {"results": results}

    def _writable(self) -> ToolService:
        service = self._service
        if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
            raise ValueError("BeatNeat can't write to the library now. Try again in a moment.")
        return service


class CutBook:
    """The cuts of the findings shown: BeatNeat's own, or where a person moved them.

    Positions are samples of the decoded song, as the request has them, so a cut nobody moved
    stays exactly where it was proposed. What a person did holds for that file and that proposal:
    a changed file, or another proposal for it, starts anew.
    """

    def __init__(self) -> None:
        self._moved: dict[_Key, dict[Side, int]] = {}
        self._chosen: set[_Key] = set()

    def clear(self) -> None:
        self._moved.clear()
        self._chosen.clear()

    def choose(self, item: Finding, wanted: bool) -> None:
        """Trim this song although there is another copy to compare, or no longer."""

        if wanted:
            self._chosen.add(_key(item))
        else:
            self._chosen.discard(_key(item))

    def chosen(self, item: Finding) -> bool:
        return _key(item) in self._chosen

    def waits(self, item: Finding) -> bool:
        """Two copies come first, and nobody has asked to trim this file all the same."""

        return item["offer"] == "compare" and not self.chosen(item)

    def has_proposal(self, item: Finding, side: Side) -> bool:
        return item.get("request") is not None and item[f"{side}_reason"] is not None

    def moved(self, item: Finding, side: Side) -> bool:
        return side in self._moved.get(_key(item), {})

    def place(self, item: Finding, side: Side) -> float | None:
        """Where this end is cut, in seconds of the file; None when it stays as it is."""

        if not self.has_proposal(item, side):
            return None
        return self._sample(item, side) / int(item["request"]["sample_rate"])

    def proposed(self, item: Finding, side: Side) -> float | None:
        if not self.has_proposal(item, side):
            return None
        request = item["request"]
        sample = request["keep_from" if side == "start" else "keep_to"]
        return int(sample) / int(request["sample_rate"])

    def move(self, item: Finding, side: Side, seconds: float) -> float:
        """Move a cut; answers where it really is, as some of the song always stays."""

        request = item["request"]
        rate, total = int(request["sample_rate"]), int(request["total_samples"])
        least = min(total, round(MINIMUM_KEPT_SECONDS * rate))
        sample = round(seconds * rate)
        if side == "start":
            sample = max(0, min(sample, self._sample(item, "end") - least))
        else:
            sample = min(total, max(sample, self._sample(item, "start") + least))
        self._moved.setdefault(_key(item), {})[side] = sample
        return sample / rate

    def reset(self, item: Finding, side: Side) -> None:
        self._moved.get(_key(item), {}).pop(side, None)

    def kept_seconds(self, item: Finding) -> float:
        if item.get("request") is None:
            # Nothing to cut, or it has been cut already: then what that left.
            return float(item["kept_seconds"])
        rate = int(item["request"]["sample_rate"])
        return (self._sample(item, "end") - self._sample(item, "start")) / rate

    def removed_seconds(self, item: Finding, side: Side) -> float:
        place = self.place(item, side)
        if place is None:
            return float(item[f"removed_{side}_seconds"])
        if side == "start":
            return place
        request = item["request"]
        return int(request["total_samples"]) / int(request["sample_rate"]) - place

    def request(self, item: Finding) -> Document | None:
        """The request for this song as it is cut now; None when nothing would be cut, or when
        it is to be compared first and was not chosen."""

        request = item.get("request")
        if request is None or self.waits(item):
            return None
        start, end = self._sample(item, "start"), self._sample(item, "end")
        if start == 0 and end == int(request["total_samples"]):
            return None
        return {
            **request,
            "keep_from": start,
            "keep_to": end,
            "start_reason": request["start_reason"] if start else None,
            "end_reason": request["end_reason"] if end < int(request["total_samples"]) else None,
        }

    def _sample(self, item: Finding, side: Side) -> int:
        moved = self._moved.get(_key(item), {}).get(side)
        if moved is not None:
            return moved
        return int(item["request"]["keep_from" if side == "start" else "keep_to"])


class TrimMarks:
    """The songs marked for the next trim (0.9.10), in the order they were marked and each as it
    was seen. A mark ends when the song's file or proposal is another one."""

    def __init__(self, cuts: CutBook) -> None:
        self._cuts = cuts
        self._songs: dict[str, Document] = {}

    def __len__(self) -> int:
        return len(self._songs)

    def __contains__(self, item: Finding) -> bool:
        marked = self._songs.get(_place(item))
        return marked is not None and _key(marked) == _key(item)

    def add(self, item: Finding) -> bool:
        """Mark a song to decide; False when nothing would be cut from it as it stands."""

        if item["state"] != "new" or self._cuts.request(item) is None:
            return False
        self._songs[_place(item)] = dict(item)
        return True

    def drop(self, path: str) -> None:
        self._songs.pop(normcase(path), None)

    def clear(self) -> None:
        self._songs.clear()

    def follow(self, items: Sequence[Finding]) -> None:
        """What was just read about marked songs: one that changed loses its mark."""

        for item in items:
            if _place(item) in self._songs and not (item in self and self.add(item)):
                self.drop(str(item["path"]))

    def songs(self) -> list[Document]:
        return list(self._songs.values())

    def at(self, path: str) -> Document | None:
        """The marked song at this path, or None when it is not marked."""

        return self._songs.get(normcase(path))


def _place(item: Finding) -> str:
    return normcase(str(item["path"]))


type _Key = tuple[object, ...]


def _key(item: Finding) -> _Key:
    request = item.get("request") or {}
    return (
        item["id"],
        *(request.get(name) for name in ("size_bytes", "modified_time_ns", "keep_from", "keep_to")),
    )


def trimmed_parts(run: Document) -> list[Document]:
    """The results of a trim, oldest first: one, or one for each part between two pauses."""

    parts: dict[str, Document] = {}
    for holder in (*(run.get("segments") or ()), run):
        result = holder.get("result") if isinstance(holder, Mapping) else None
        if isinstance(result, Mapping) and result.get("run_id"):
            parts[str(result["run_id"])] = dict(result)
    return list(parts.values())


# This many of the last looks are asked what they left unread.
_LOOKS: Final = 10


def whole_library(run: Document) -> bool:
    """Whether a look was for every file of the Library."""

    asked = run.get("arguments") or {}
    return asked.get("paths") is None and not asked.get("only_unreadable")


def unread_of(run: Document) -> dict[str, int]:
    """The files of this look that got no answer: {reason: files}. No look opens the ones that the
    last scan could not reach: they have a number of their own."""

    result = run.get("result") or {}
    told = {str(reason): int(count) for reason, count in (result.get("unread") or {}).items()}
    if away := int(result.get("out_of_reach_count") or 0):
        told["unreachable"] = told.get("unreachable", 0) + away
    return told


def left_unread(before: Mapping[str, int], run: Document) -> dict[str, int]:
    """What is unread after this look. A look at the whole Library counts anew. A smaller one says
    nothing about the other files, so what was unread ``before`` still counts."""

    now = unread_of(run)
    if not run.get("result") or not whole_library(run):
        for reason, count in before.items():
            now[reason] = max(count, now.get(reason, 0))
    return now


def last_unread(service: ToolService) -> dict[str, int]:
    """The same for the earlier looks, back to the last one at the whole Library."""

    looks: list[Document] = []
    for listed in service.list_operation_runs(operation=FIND, limit=_LOOKS).get("runs") or ():
        if listed.get("status") not in {"completed", "cancelled"}:
            continue
        try:
            looks.append(service.get_operation_run(str(listed["run_id"])))
        except (LookupError, ValueError, DesktopServerRefused):
            # It was taken off the list of runs since.
            continue
        if looks[-1].get("result") and whole_library(looks[-1]):
            break
    unread: dict[str, int] = {}
    for look in reversed(looks):
        unread = left_unread(unread, look)
    return unread


def _journal_entries(service: ToolService, run_id: str | None = None) -> Iterator[Document]:
    page = service.lossless_repairs_journal(run_id=run_id, limit=_JOURNAL_ENTRIES)
    while True:
        yield from page["entries"]
        before = page.get("next_before")
        if before is None:
            return
        page = service.lossless_repairs_journal(
            run_id=run_id, limit=_JOURNAL_ENTRIES, before=before
        )


def unfinished_trims(service: ToolService, run: Finding) -> Document:
    """What the journal says about a trim that did not finish: how many of its songs it
    ``trimmed``, how many have their originals ``back`` since, and how many are ``half`` done;
    ``songs``: how each of them stands (``repair_owners.how_it_stands``), by path; ``parts``: the
    ones that an Undo would put back, as a trim's results have them (:func:`trimmed_parts`).
    ``open`` has a line for each song, of any trim, that each start looks at again
    (``automation/media_repairs``).
    Its words are Activity's. ``run`` is empty to ask only for these."""

    from beatneat.application.activity_feed import not_finished
    from beatneat.automation.repair_owners import how_it_stands, looked_at_again

    began = when(run.get("started_at"))
    told: Document = {
        "run_id": str(run.get("run_id") or ""),
        "trimmed": 0,
        "back": 0,
        "half": 0,
        "open": [],
        "songs": {},
        "parts": [],
    }
    parts: dict[str, Document] = {}
    for entry in _journal_entries(service):
        if entry["started"].get("kind") != KIND:
            continue
        if looked_at_again(entry["state"], entry["outcome"]):
            why = not_finished(entry["message"], entry["outcome"])
            told["open"].append(f"{Path(str(entry['scope'])).name} · {why}")
        at = when(entry["started_at"])
        if began is None or at is None or at < began:
            continue
        stands = how_it_stands(entry["state"], entry["outcome"])
        # The newest entry of a song comes first.
        told["songs"].setdefault(str(entry["scope"]), stands)
        if stands != "failed":
            told[{"repaired": "trimmed", "back": "back", "open": "half"}[stands]] += 1
        if stands in {"repaired", "open"} and (part_id := entry.get("run_id")):
            part = parts.setdefault(
                part_id, {"run_id": part_id, "repaired_count": 0, "results": []}
            )
            part["repaired_count"] += stands == "repaired"
            state = "REPAIRED" if stands == "repaired" else "STARTED"
            part["results"].append(
                {"path": str(entry["scope"]), "state": state, "repair_id": entry.get("id")}
            )
    # The journal has the newest first, and a trim's results the oldest.
    told["parts"] = list(reversed(parts.values()))
    return told


def trims_now(service: ToolService, run_ids: Sequence[str]) -> Document:
    """How the songs of these trims stand now: some can be undone in Activity since."""

    from beatneat.automation.repair_owners import how_it_stands

    told: Document = {"runs": tuple(run_ids), "repaired": 0, "back": 0, "open": 0, "failed": 0}
    # 0.9.8: the songs an Undo would put back now (trimmed, or open), for its confirmation.
    paths: dict[str, None] = {}
    for run_id in run_ids:
        for entry in _journal_entries(service, run_id):
            stands = how_it_stands(entry["state"], entry["outcome"])
            told[stands] += 1
            if stands in {"repaired", "open"} and entry.get("scope"):
                paths[str(entry["scope"])] = None
    told["paths"] = tuple(paths)
    return told


def when(value: object) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def sure_songs(service: ToolService) -> list[Document]:
    """Every song to decide that only loses exact silence, on all pages of the list."""

    found: list[Document] = []
    while True:
        page = service.invoke(
            FINDINGS,
            {
                "limit": _SONGS_AT_ONCE,
                "offset": len(found),
                "state": "new",
                "reasons": [],
                "confidences": ["sure"],
            },
        )
        found.extend(page["items"])
        if not page["items"] or len(found) >= int(page["total"]):
            return found


def read_levels(path: Path, ffmpeg: str | None, is_cancelled: Callable[[], bool]) -> list[float]:
    """The loudness of each hundredth of a second of a file, for the page's picture."""

    if ffmpeg is None:
        raise ValueError("Set the ffmpeg executable in Settings to see the sound.")
    if not path.is_file():
        raise ValueError("The file is not there any more. Scan its folder, then look again.")
    read = read_whole(path, ffmpeg=ffmpeg, keep_seconds=0, is_cancelled=is_cancelled)
    if read.state != "read":
        raise ValueError("The sound of this file could not be read.")
    return list(read.levels)


__all__ = [
    "DISMISS",
    "EXECUTE",
    "FIND",
    "FINDINGS",
    "PREVIEW",
    "UNDO",
    "CutBook",
    "Document",
    "Finding",
    "ServiceTrimmer",
    "SongTrimmer",
    "TrimMarks",
    "last_unread",
    "left_unread",
    "only_compared",
    "read_levels",
    "sure_songs",
    "trimmed_parts",
    "trims_now",
    "unfinished_trims",
    "unread_of",
    "when",
    "whole_library",
]
