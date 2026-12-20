"""beatneat_plugin: a small SDK for BeatNeat plugins of the plugin API 1.0.

A plugin is a WebAssembly component of the world ``beatneat:plugin@1.0.0``: the app calls
its ``handle(frame)`` and it may call the app's ``host(frame)``, each one JSON frame. This module
hides the frames. A plugin makes one :class:`Plugin`, registers its contributions on it and
binds it to the world's ``host`` function in ``app.py``::

    PLUGIN = Plugin()

    @PLUGIN.check("titles-in-capitals")
    def titles(batch, results, host):
        for track in batch.tracks:
            ...
            results.propose(track, {"title": tidy}, "The title is written in capital letters.")

and ``app.py`` (what componentize-py builds) only forwards ``handle``. The plugin never prints:
it has no console, and the host keeps its log lines (:meth:`Host.log`).

Standard library only; MIT licensed, like the plugin API. Copy this folder into a plugin's
``src`` folder unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

API = "1.0"
_COMPACT = (",", ":")


def _frame(document: Mapping[str, Any]) -> str:
    return json.dumps(dict(document), ensure_ascii=False, separators=_COMPACT)


@dataclass(frozen=True)
class Response:
    """A page the app fetched for the plugin: its status, content type and text."""

    status: int
    content_type: str
    body: str


class Host:
    """What a plugin may ask the app for, one request at a time."""

    def __init__(self, call: Callable[[str], str] | None = None) -> None:
        self._call = call
        self.last_refusal: str | None = None

    def bind(self, call: Callable[[str], str]) -> None:
        self._call = call

    def _ask(self, document: Mapping[str, Any]) -> dict[str, Any]:
        if self._call is None:
            raise RuntimeError("The plugin is not bound to its host.")
        answer = json.loads(self._call(_frame(document)))
        if not isinstance(answer, dict):
            raise ValueError("The host's answer is not an object.")
        if answer.get("type") == "refused":
            self.last_refusal = str(answer.get("reason", ""))
        return answer

    def fetch(self, url: str) -> Response | None:
        """An HTTPS GET the app makes, only to a host the manifest declares and the user
        granted; ``None`` when it failed or was refused (:attr:`last_refusal` says why)."""

        answer = self._ask({"type": "fetch", "url": url})
        if answer.get("type") != "fetched":
            if answer.get("type") == "failed":
                self.last_refusal = str(answer.get("reason", ""))
            return None
        return Response(
            int(answer.get("status", 0)),
            str(answer.get("content_type", "")),
            str(answer.get("body", "")),
        )

    def log(self, message: str, level: str = "info") -> None:
        self._ask({"type": "log", "level": level, "message": message[:1000] or "-"})

    def get(self, key: str) -> Any:
        """A value the plugin stored (``None`` when there is none)."""

        return self._ask({"type": "store_get", "key": key}).get("value")

    def set(self, key: str, value: Any) -> bool:
        """Store ``value`` (JSON; ``None`` deletes it); False when the store refused it."""

        return self._ask({"type": "store_set", "key": key, "value": value}).get("type") == "ok"

    def progress(self, done: int, total: int) -> None:
        self._ask({"type": "progress", "done": max(0, done), "total": max(0, total)})


@dataclass(frozen=True)
class Track:
    """One track as the plugin sees it: its reference for this batch and its granted fields."""

    ref: str
    values: Mapping[str, Any]

    def get(self, name: str) -> Any:
        return self.values.get(name)

    def text(self, name: str) -> str:
        """A text field, or "" when the track has none."""

        value = self.values.get(name)
        return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class Batch:
    """One batch: its tracks, the run it belongs to, its place in the run and its options."""

    contribution: str
    run: str
    index: int
    count: int
    options: Mapping[str, Any]
    tracks: tuple[Track, ...]
    album: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Finish:
    """The call after a run's last batch: the run, its options and, for a report, the page."""

    contribution: str
    run: str
    options: Mapping[str, Any]
    page: int = 1


@dataclass
class Report:
    """One page of a report's table."""

    title: str
    columns: list[str]
    rows: list[list[Any]] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)
    more: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "columns": list(self.columns),
            "rows": [list(row) for row in self.rows],
            "summary": list(self.summary),
            "more": self.more,
        }


class Results:
    """What one batch sends back."""

    def __init__(self) -> None:
        self.proposals: list[dict[str, Any]] = []
        self.findings: list[dict[str, Any]] = []
        self.evidence: list[dict[str, Any]] = []

    def propose(
        self,
        track: Track,
        fields: Mapping[str, Any],
        reason: str,
        evidence: Iterable[Mapping[str, Any]] = (),
    ) -> None:
        """A proposal into Review: the granted fields to change and why, in plain words."""

        self.proposals.append(
            {
                "track": track.ref,
                "fields": dict(fields),
                "reason": reason,
                "evidence": [dict(item) for item in evidence],
            }
        )

    def finding(
        self,
        track: Track,
        level: str,
        summary: str,
        detail: str | None = None,
        field_name: str | None = None,
    ) -> None:
        """A check's finding: ``attention`` or ``info``."""

        document: dict[str, Any] = {"track": track.ref, "level": level, "summary": summary}
        if detail:
            document["detail"] = detail
        if field_name:
            document["field"] = field_name
        self.findings.append(document)

    def add_evidence(
        self,
        track: Track,
        field_name: str,
        supports: bool,
        summary: str,
        weight: float = 0.5,
        url: str | None = None,
    ) -> None:
        """A source's evidence about one field: it supports or conflicts with the track."""

        document: dict[str, Any] = {
            "track": track.ref,
            "field": field_name,
            "supports": supports,
            "weight": weight,
            "summary": summary,
        }
        if url:
            document["url"] = url
        self.evidence.append(document)

    def frame(self, report: Report | None = None) -> dict[str, Any]:
        document: dict[str, Any] = {
            "type": "results",
            "proposals": self.proposals,
            "findings": self.findings,
            "evidence": self.evidence,
        }
        if report is not None:
            document["report"] = report.document()
        return document


BatchHandler = Callable[[Batch, Results, Host], None]
FinishHandler = Callable[[Finish, Host], Report | None]


class Plugin:
    """A plugin's contributions, and the frames they answer."""

    def __init__(self) -> None:
        self.host = Host()
        # What the user granted this plugin, as ``initialize`` told it (``network``: its hosts).
        self.grants: dict[str, Any] = {}
        self._batches: dict[str, BatchHandler] = {}
        self._finishes: dict[str, FinishHandler] = {}

    def bind(self, call: Callable[[str], str]) -> None:
        """Bind the plugin to the world's ``host`` function (in ``app.py``)."""

        self.host.bind(call)

    def _register(self, key: str) -> Callable[[BatchHandler], BatchHandler]:
        def register(handler: BatchHandler) -> BatchHandler:
            self._batches[key] = handler
            return handler

        return register

    def check(self, key: str) -> Callable[[BatchHandler], BatchHandler]:
        return self._register(key)

    def source(self, key: str) -> Callable[[BatchHandler], BatchHandler]:
        return self._register(key)

    def report(self, key: str) -> Callable[[BatchHandler], BatchHandler]:
        return self._register(key)

    def finish(self, key: str) -> Callable[[FinishHandler], FinishHandler]:
        """What a contribution does after the run's last batch (a report returns its page)."""

        def register(handler: FinishHandler) -> FinishHandler:
            self._finishes[key] = handler
            return handler

        return register

    def handle(self, frame: str) -> str:
        """The answer to one frame from the app."""

        message = json.loads(frame)
        kind = message.get("type")
        if kind == "initialize":
            grants = message.get("grants")
            self.grants = dict(grants) if isinstance(grants, dict) else {}
            return _frame({"type": "ready", "api": API})
        if kind == "run_batch":
            key = str(message.get("contribution", ""))
            batch_place = message.get("batch") or {}
            batch = Batch(
                contribution=key,
                run=str(message.get("run", "")),
                index=int(batch_place.get("index", 1)),
                count=int(batch_place.get("count", 1)),
                options=dict(message.get("options") or {}),
                tracks=tuple(
                    Track(
                        str(item.get("ref")),
                        {name: value for name, value in item.items() if name != "ref"},
                    )
                    for item in message.get("tracks", [])
                ),
                album=message.get("album"),
            )
            results = Results()
            handler = self._batches.get(key)
            if handler is not None:
                handler(batch, results, self.host)
            return _frame(results.frame())
        if kind == "finish":
            key = str(message.get("contribution", ""))
            done = Finish(
                contribution=key,
                run=str(message.get("run", "")),
                options=dict(message.get("options") or {}),
                page=int(message.get("page", 1)),
            )
            finisher = self._finishes.get(key)
            report = finisher(done, self.host) if finisher is not None else None
            return _frame(Results().frame(report))
        return _frame({"type": "ok"})


__all__ = [
    "API",
    "Batch",
    "Finish",
    "Host",
    "Plugin",
    "Report",
    "Response",
    "Results",
    "Track",
]
