"""What the page Trim song starts and ends works with, without a widget (0.9.1).

* :class:`SongTrimmer` is the part of BeatNeat that cuts songs, as the page needs it: show what a
  cut does, do it, and put it back. :class:`ServiceTrimmer` is the real one, the operations
  ``audio.trim.preview``, ``audio.trim.execute`` and ``audio.trim.undo``. A confirmation is good for
  one trim, so each one has a preview of its own.
* :class:`CutBook` remembers the cuts a person moved, and the songs chosen to be trimmed though
  they are to be compared first, until the page closes. It makes the request for a finding.
* :func:`unfinished_trims` says what became of the songs of a trim that did not finish, from the
  journal and in Activity's words.
* :func:`read_levels` reads the sound the page draws.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from beatneat.application.audio_trim import KIND
from beatneat.audio.edge_audio import read_whole
from beatneat.domain.trim_plan import MINIMUM_KEPT_SECONDS
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.trim_waveform import Side

FIND: Final = "audio.trim.find"
FINDINGS: Final = "audio.trim.findings"
DISMISS: Final = "audio.trim.dismiss"
PREVIEW: Final = "audio.trim.preview"
EXECUTE: Final = "audio.trim.execute"
UNDO: Final = "audio.trim.undo"
# The most songs one trim takes.
MAXIMUM_TRIMMED: Final = 256
# So many of the journal's newest entries hold the songs of the last trim.
_JOURNAL_ENTRIES: Final = 1_000

type Document = dict[str, Any]
type Finding = Mapping[str, Any]


def only_compared(item: Finding) -> bool:
    """Two copies to compare, and nothing to cut."""

    return item["offer"] == "compare" and not (item["start_reason"] or item["end_reason"])


class SongTrimmer(Protocol):
    """What cuts songs. Every call may take long: the page makes them away from its window."""

    def preview(self, requests: Sequence[Document]) -> Document:
        """What each cut does; ``confirmation_id`` is None when none can be done."""

    def trim(
        self, requests: Sequence[Document], confirmation_id: str, paused_run: str = ""
    ) -> Document:
        """Start trimming the previewed songs, or go on with the paused run of them; answers the
        operation run that does it."""

    def undo(self, run_ids: Sequence[str]) -> Document:
        """Put the songs of one trim back as they were: one journal run, or one for each part of
        a trim that was paused."""


class ServiceTrimmer:
    """:class:`SongTrimmer` with the service's own operations, here or through the server."""

    def __init__(self, service: ToolService) -> None:
        self._service = service

    def preview(self, requests: Sequence[Document]) -> Document:
        return self._writable().invoke(PREVIEW, {"requests": list(requests)})

    def trim(
        self, requests: Sequence[Document], confirmation_id: str, paused_run: str = ""
    ) -> Document:
        arguments = {"requests": list(requests), "confirmation_id": confirmation_id}
        service = self._writable()
        if paused_run:
            return resume_run(service, paused_run, arguments)
        return submit_run(service, EXECUTE, arguments)

    def undo(self, run_ids: Sequence[str]) -> Document:
        service = self._writable()
        results: list[Any] = []
        for run_id in run_ids:
            results.extend(service.invoke(UNDO, {"run_id": run_id}).get("results") or ())
        return {"results": results}

    def _writable(self) -> ToolService:
        service = self._service
        if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to trim songs.")
        return service


def submit_run(service: ToolService, operation: str, arguments: Document) -> Document:
    """Start an operation as a run the page can follow, pause and cancel."""

    if not isinstance(service, ToolServerService):
        service.operation_runs.background = True
    return service.submit_operation_run(operation, arguments, transport="desktop")


def resume_run(service: ToolService, run_id: str, arguments: Document | None = None) -> Document:
    if not isinstance(service, ToolServerService):
        service.operation_runs.background = True
    return service.resume_operation_run(run_id, arguments=arguments)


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


def unfinished_trims(service: ToolService, run: Finding) -> Document:
    """What the journal says about a trim that did not finish: how many of its songs it
    ``trimmed``, how many have their originals ``back`` since, and how many are ``half`` done.
    ``open`` has a line for each song, of any trim, that each start looks at again
    (``automation/media_repairs``). Its words are Activity's. ``run`` is empty to ask only for
    these."""

    from beatneat.application.activity_feed import not_finished
    from beatneat.automation.repair_owners import how_it_stands, looked_at_again

    began = _when(run.get("started_at"))
    told: Document = {
        "run_id": str(run.get("run_id") or ""),
        "trimmed": 0,
        "back": 0,
        "half": 0,
        "open": [],
    }
    for entry in service.lossless_repairs_journal(limit=_JOURNAL_ENTRIES)["entries"]:
        if entry["started"].get("kind") != KIND:
            continue
        if looked_at_again(entry["state"], entry["outcome"]):
            why = not_finished(entry["message"], entry["outcome"])
            told["open"].append(f"{Path(str(entry['scope'])).name} · {why}")
        at = _when(entry["started_at"])
        if began is None or at is None or at < began:
            continue
        stands = how_it_stands(entry["state"], entry["outcome"])
        if stands != "failed":
            told[{"repaired": "trimmed", "back": "back", "open": "half"}[stands]] += 1
    return told


def trims_now(service: ToolService, run_ids: Sequence[str]) -> Document:
    """How the songs of these trims stand now: some can be undone in Activity since."""

    from beatneat.automation.repair_owners import how_it_stands

    told: Document = {"runs": tuple(run_ids), "repaired": 0, "back": 0, "open": 0, "failed": 0}
    # 0.9.8: the songs an Undo would put back now (trimmed, or open), for its confirmation.
    paths: dict[str, None] = {}
    for run_id in run_ids:
        journal = service.lossless_repairs_journal(run_id=run_id, limit=_JOURNAL_ENTRIES)
        for entry in journal["entries"]:
            stands = how_it_stands(entry["state"], entry["outcome"])
            told[stands] += 1
            if stands in {"repaired", "open"} and entry.get("scope"):
                paths[str(entry["scope"])] = None
    told["paths"] = tuple(paths)
    return told


def _when(value: object) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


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
    "MAXIMUM_TRIMMED",
    "PREVIEW",
    "UNDO",
    "CutBook",
    "Document",
    "Finding",
    "ServiceTrimmer",
    "SongTrimmer",
    "only_compared",
    "read_levels",
    "resume_run",
    "submit_run",
    "trimmed_parts",
    "trims_now",
    "unfinished_trims",
]
