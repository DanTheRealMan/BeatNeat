"""The Review read model of Review in a browser (0.8.62, T0913).

Pages of 50 rows (at most 100) are read with **keyset paging**: the queue's order (confidence,
highest first, then the inventory record) and a cursor naming the last row shown, bound to the
query and the view's revision. Nothing ever pages by offset over the whole projection.

* **The first page** of a plain queue (a state, no filter or search, the queue's order) is one
  indexed database read of the shared queue projection (``review_repository``), limited to the
  page: it answers before anything else is built.
* **Filters, search and other orders** use a compact **index** of the whole queue built off the
  event loop in the background (the queue read in worker processes, the path changes in worker
  processes, then each row's facet mask as the desktop computes it: ``application.review_facets``,
  ``application.review_rows``). It keeps ids, masks, the search text and sort keys, never the
  rows themselves; each page reads its rows from the database by id. Counts say ``loading``
  until it is ready, and it is rebuilt after the Review revision changes.
* **Opaque references.** A row or a job is named by a keyed reference (``RefCodec``) the server
  resolves; no path or inventory id ever appears in a URL.
* **The Review revision** (``ReviewRevision``) is a cheap change marker: ``PRAGMA data_version``
  on a dedicated read-only connection wakes it, then the change generations the writer's own
  transactions bump by trigger (``db/data_generations``: candidates, Review and reviewer
  decisions, research results, inventory records) are compared, so an approval, a Keep as is
  or an Undo decision made in any window changes it at the next check (once a second). A run's
  heartbeat alone changes none of them.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from array import array
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import BrokenExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from itertools import compress
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application.confidence_calibration import displayed_confidence
from beatneat.application.evidence_confidence import confidence_threshold_of
from beatneat.application.field_policies import policies_of
from beatneat.application.gui_yield import (
    NEW_REQUEST_SECONDS,
    giving_way_to_requests,
    pause_for_gui,
)
from beatneat.application.metadata_comparison import (
    DIFFERENCE_LABELS,
    describe_difference,
    difference_runs,
)
from beatneat.application.parallel_work import WorkerPool
from beatneat.application.review_facets import (
    BITS,
    FACETS,
    ReviewDynamic,
    ReviewFacets,
    ReviewQuery,
    bits_at,
    bits_of,
    changed_field_bits,
    changes_text,
    counts_for,
    evidence_text,
    facets_of,
    mask_percent,
    query_bits,
    row_facet_mask,
    sources_of,
)
from beatneat.application.review_lists import (
    count_kept_tracks,
    kept_track_ids,
    read_kept_tracks,
    read_review_list_facts,
)
from beatneat.application.review_preconditions import preconditions_of
from beatneat.application.review_queue_paths import (
    path_change_kinds,
    review_item_path_change_kind,
)
from beatneat.application.review_rows import (
    REVIEW_FIELD_LABELS,
    review_damage_badge,
    review_item_requires_album_recheck,
    review_item_requires_identity_recheck,
    review_search_text,
    review_state_word_pair,
)
from beatneat.application.review_warnings import approval_warnings
from beatneat.application.worker_reads import read_in_worker
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.field_policies import FieldPolicies
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS, ReviewState

from .reads import ReadsBusy, note_raw_sql, read_session_factory

PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
STATES: Final = ("decide", "approved", "applied", "kept", "skipped", "all")
SORTS: Final = ("queue", "file", "artist", "title", "album", "confidence")
MAX_TERMS: Final = 8
MAX_TERM_LENGTH: Final = 80
MAX_REFS: Final = 400_000
# The index is rebuilt at most this often while the revision keeps changing (a long Apply).
REBUILD_SECONDS: Final = 120.0
# How often a kept confidence walk checks whether research added candidates.
WALK_SECONDS: Final = 2.0
_WALK_CHUNK: Final = 200
# Until the whole walk is kept, a page reads prefixes of this many candidates.
_PREFIX_ROWS: Final = 4_000
# Every candidate a row of the state can show now or after a decision (approve: proposed to
# selected; Keep as is: proposed to rejected; Undo decision: back to proposed; Apply: selected
# to applied), so a decision never makes a kept walk miss a row: only new candidates do. The
# Approved state is small and is read directly.
_WALK_STATUSES: Final[dict[str, tuple[str, ...]]] = {
    "decide": ("proposed", "selected", "rejected"),
    "applied": ("applied", "selected"),
    "all": ("proposed", "selected", "rejected", "applied"),
}
_REF_PREFIX: Final = {"row": "r", "run": "j"}


class CachedSettings:
    """The service's settings, read at most once per ``ttl`` seconds (a database read)."""

    def __init__(self, read: Callable[[], Any], *, ttl: float = 1.0) -> None:
        self._read = read
        self._ttl = ttl
        self._lock = threading.Lock()
        self._value: Any = None
        self._at = float("-inf")

    def __call__(self) -> Any:
        with self._lock:
            now = time.monotonic()
            if self._value is None or now - self._at >= self._ttl:
                self._value = self._read()
                self._at = now
            return self._value

    def forget(self) -> None:
        with self._lock:
            self._at = float("-inf")

    def reload(self, read: Callable[[], Any] | None = None) -> Any:
        """Read now with ``read`` (else the usual reader) and keep the value, under the same
        lock as every cached read: a read already under way finishes first, and none runs
        meanwhile (0.8.62 hardening: the forced reads of Review in a browser)."""

        with self._lock:
            self._value = (read or self._read)()
            self._at = time.monotonic()
            return self._value


class StaleReference(LookupError):
    """A row or job reference this server does not know (any more)."""


class RefCodec:
    """Keyed opaque references for rows and jobs (bounded; per server process)."""

    def __init__(self, secret: bytes | None = None, *, limit: int = MAX_REFS) -> None:
        self._secret = secret or secrets.token_bytes(32)
        self._limit = limit
        self._lock = threading.Lock()
        self._rows: OrderedDict[str, int] = OrderedDict()
        self._row_refs: dict[int, str] = {}
        self._runs: OrderedDict[str, str] = OrderedDict()

    def _mac(self, kind: str, value: str) -> str:
        digest = hmac.new(self._secret, f"{kind}:{value}".encode(), hashlib.sha256).digest()
        return _REF_PREFIX[kind] + base64.urlsafe_b64encode(digest[:12]).decode("ascii")

    def row(self, record_id: int) -> str:
        with self._lock:
            found = self._row_refs.get(record_id)
            if found is not None:
                self._rows.move_to_end(found)
                return found
            ref = self._mac("row", str(int(record_id)))
            self._rows[ref] = int(record_id)
            self._row_refs[int(record_id)] = ref
            while len(self._rows) > self._limit:
                _old, old_id = self._rows.popitem(last=False)
                self._row_refs.pop(old_id, None)
            return ref

    def row_id(self, ref: str) -> int:
        with self._lock:
            found = self._rows.get(ref) if isinstance(ref, str) else None
        if found is None:
            raise StaleReference("This row is no longer listed. Refresh the queue.")
        return found

    def run(self, run_id: str) -> str:
        ref = self._mac("run", run_id)
        with self._lock:
            self._runs[ref] = run_id
            self._runs.move_to_end(ref)
            while len(self._runs) > 2_000:
                self._runs.popitem(last=False)
        return ref

    def run_id(self, ref: str) -> str:
        with self._lock:
            found = self._runs.get(ref) if isinstance(ref, str) else None
        if found is None:
            raise StaleReference("This job is no longer listed. Refresh the jobs.")
        return found


@dataclass(frozen=True, slots=True)
class QueueQuery:
    """What the browser's queue shows: a state, facets, search terms and an order."""

    state: str = "decide"
    facets: frozenset[str] = frozenset()
    terms: tuple[str, ...] = ()
    sort: str = "queue"
    descending: bool = False

    @classmethod
    def parse(
        cls,
        *,
        state: str | None,
        facets: str | None,
        search: str | None,
        sort: str | None,
        descending: bool,
    ) -> QueueQuery:
        chosen = state or "decide"
        if chosen not in STATES:
            raise ValueError("Choose a listed state.")
        keys = frozenset(item for item in (facets or "").split(",") if item)
        if len(keys) > 40 or not keys <= set(FACETS):
            raise ValueError("Choose listed filters.")
        words = tuple(
            dict.fromkeys(word.casefold() for word in (search or "").split() if word.strip())
        )
        if len(words) > MAX_TERMS or any(len(word) > MAX_TERM_LENGTH for word in words):
            raise ValueError("Use at most eight search words of up to 80 characters.")
        order = sort or "queue"
        if order not in SORTS:
            raise ValueError("Choose a listed order.")
        return cls(chosen, keys, words, order, bool(descending))

    @property
    def plain(self) -> bool:
        """A state in the queue's own order: the database answers it directly."""

        return (
            not self.facets
            and not self.terms
            and self.sort == "queue"
            and not self.descending
            and self.state in {"decide", "approved", "applied", "all"}
        )

    def digest(self) -> str:
        document = json.dumps(
            [self.state, sorted(self.facets), list(self.terms), self.sort, self.descending]
        )
        return hashlib.sha256(document.encode()).hexdigest()[:16]

    def document(self) -> dict[str, object]:
        return {
            "state": self.state,
            "facets": sorted(self.facets),
            "search": " ".join(self.terms),
            "sort": self.sort,
            "descending": self.descending,
        }


@dataclass(frozen=True, slots=True)
class Cursor:
    """The last row a page showed: its order key and record, the query and the revision."""

    query: str
    revision: str
    key: float | str
    record_id: int

    def encode(self) -> str:
        raw = json.dumps([self.query, self.revision, self.key, self.record_id]).encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, value: str, query: QueueQuery) -> Cursor:
        try:
            padded = value + "=" * (-len(value) % 4)
            document = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
            digest, revision, key, record_id = document
            if not isinstance(record_id, int) or not isinstance(key, (int, float, str)):
                raise ValueError
            if not isinstance(digest, str) or not isinstance(revision, str):
                raise ValueError
        except (ValueError, TypeError, UnicodeError, json.JSONDecodeError):
            raise ValueError("This page link is not valid. Start from the top.") from None
        if digest != query.digest():
            raise ValueError("The filters changed. Start from the top.")
        return cls(digest, revision, key, record_id)


# -- the Review revision --------------------------------------------------------------------

# The change generations of migration 0084 (``db/data_generations``): counters the writer's
# own transaction bumps by trigger whenever a candidate, a Review decision, a research result,
# a reviewer decision or its events, or an inventory record changes, in any process. Run
# heartbeats and other tables leave them as they are.
_MARKERS: Final = text(
    "SELECT name, generation FROM data_generations "
    "WHERE name IN ('identification', 'cover_journal', 'inventory') ORDER BY name"
)


def review_markers(session: Session) -> tuple[object, ...]:
    """The Review change markers (see the module): one read of a tiny table."""

    return tuple(tuple(row) for row in session.execute(_MARKERS).all())


class ReviewRevision:
    """The Review revision: a wake hint from ``PRAGMA data_version``, then the markers."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        database: Path | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        interval: float = 1.0,
    ) -> None:
        self._factory = session_factory
        self._database = database
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._probe: sqlite3.Connection | None = None
        self._data_version: int | None = None
        self._markers: tuple[object, ...] | None = None
        self._local = 0
        self._value = "0"
        self._checked = float("-inf")

    @property
    def local(self) -> int:
        """How many decisions this server recorded (``bump``)."""

        return self._local

    def bump(self) -> None:
        """A decision this server recorded: the revision changes at once."""

        with self._lock:
            self._local += 1
            self._checked = float("-inf")

    def _wake(self) -> bool:
        """Whether another connection committed since the last check (True when unknown)."""

        if self._database is None:
            return True
        try:
            if self._probe is None:
                uri = Path(self._database).absolute().as_uri() + "?mode=ro"
                self._probe = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=1)
            value = int(self._probe.execute("PRAGMA data_version").fetchone()[0])
        except sqlite3.Error:
            self._probe = None
            return True
        changed = value != self._data_version
        self._data_version = value
        return changed

    def current(self, *, force: bool = False) -> str:
        """The revision now (the markers are read at most once per ``interval``, and only
        after another connection committed)."""

        with self._lock:
            now = self._clock()
            if not force and now - self._checked < self._interval:
                return self._value
            self._checked = now
            if self._markers is None or self._wake():
                with self._factory() as session:
                    self._markers = review_markers(session)
            self._value = hashlib.sha256(repr((self._markers, self._local)).encode()).hexdigest()[
                :16
            ]
            return self._value

    def close(self) -> None:
        with self._lock:
            if self._probe is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._probe.close()
                self._probe = None


# -- one row as the browser shows it --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RowFacts:
    """What one row shows and filters by (the desktop's own calculations)."""

    has_changes: bool
    path_kind: str
    mask: int
    shown: float | None
    attention: bool
    state_word: str
    decide: bool
    awaits_apply: bool
    applied: bool
    tone: str


def comparison_field(name: str, current: str | None, proposed: str | None) -> dict[str, Any]:
    """The displayed pair and plain spans for safe browser rendering."""
    if name == "genre":
        current = "; ".join(split_genre_values((current,)))
        proposed = None if proposed is None else "; ".join(split_genre_values((proposed,)))
    now = current or ""
    after = now if proposed is None else proposed
    kind = describe_difference(now, after)
    before_runs, after_runs = difference_runs(now, after) if kind != "same" else ((), ())
    return {
        "name": name,
        "label": "File name" if name == "filename" else REVIEW_FIELD_LABELS[name],
        "now": now,
        "proposed": after,
        "changes": kind != "same",
        "difference": DIFFERENCE_LABELS[kind],
        "now_runs": before_runs,
        "proposed_runs": after_runs,
    }


def row_facts(
    item: ReviewQueueItem,
    *,
    path_kind: str,
    confidence_routing: str,
    confidence_threshold: int,
) -> RowFacts:
    metadata_fields = changed_field_bits(item)
    has_changes = bool(metadata_fields)
    rechecks = (
        review_item_requires_identity_recheck(item),
        review_item_requires_album_recheck(item),
    )
    pair = review_state_word_pair(
        item, has_metadata_changes=has_changes, artwork_updated=False, rechecks=rechecks
    )
    shown = displayed_confidence(
        item.confidence_score,
        item.evidence_confidence,
        confidence_routing,
        threshold=confidence_threshold,
        evidence_json=item.evidence_confidence_json,
    )
    attention = rechecks[0] or rechecks[1] or bool(approval_warnings(item))
    mask = row_facet_mask(
        item,
        path_kind=path_kind,
        attention=attention,
        shown=shown,
        has_changes=has_changes,
        metadata_fields=metadata_fields,
    )
    applied = item.candidate_status == "applied"
    awaits = bool(
        item.review_state == ReviewState.APPROVED.value
        and not applied
        and (
            item.saved_cover
            or has_changes
            or (path_kind != "none" and item.effective_change_state != "no_changes")
        )
    )
    tone = (
        "success"
        if applied and not item.apply_undone
        else "failure"
        if item.damaged_source
        else "attention"
        if attention
        else "neutral"
    )
    return RowFacts(
        has_changes=has_changes,
        path_kind=path_kind,
        mask=mask,
        shown=shown,
        attention=attention,
        state_word=pair[path_kind != "none"],
        decide=item.apply_undone
        or (item.review_state == ReviewState.REQUIRED.value and not applied),
        awaits_apply=awaits,
        applied=applied and not item.apply_undone,
        tone=tone,
    )


def _folder_key(path: str) -> str:
    return os.path.normcase(os.path.dirname(path))


# -- the background index -------------------------------------------------------------------


@dataclass(slots=True)
class QueueIndex:
    """The whole queue at one revision, compactly: ids, masks, search text, orders."""

    revision: str
    built_at: float
    seconds: float
    ids: array[int]
    position: dict[int, int]
    search: list[str]
    facets: ReviewFacets
    threshold_percent: int
    keys: dict[str, list[Any]] = field(default_factory=dict)
    orders: dict[str, list[int]] = field(default_factory=dict)
    ranks: dict[str, array[int]] = field(default_factory=dict)
    held: frozenset[int] = frozenset()
    _search_cache: OrderedDict[tuple[str, ...], int] = field(default_factory=OrderedDict)
    letter_policies: tuple[FieldPolicies, str] | None = None

    @property
    def rows(self) -> int:
        return len(self.ids)

    def held_bits(self) -> int:
        return bits_at((self.position[i] for i in self.held if i in self.position), self.rows)

    def skipped_bits(self, skipped: Iterable[int]) -> int:
        return bits_at((self.position[i] for i in skipped if i in self.position), self.rows)

    def search_bits(self, terms: tuple[str, ...]) -> int | None:
        if not terms:
            return None
        found = self._search_cache.get(terms)
        if found is not None:
            self._search_cache.move_to_end(terms)
            return found
        flags = bytearray(self.rows)
        texts = self.search
        for position, value in enumerate(texts):
            if all(term in value for term in terms):
                flags[position] = 1
        found = bits_of(flags)
        self._search_cache[terms] = found
        while len(self._search_cache) > 16:
            self._search_cache.popitem(last=False)
        return found


def _sort_orders(
    keys: Mapping[str, list[Any]],
) -> tuple[dict[str, list[int]], dict[str, array[int]]]:
    orders: dict[str, list[int]] = {}
    ranks: dict[str, array[int]] = {}
    for name, values in keys.items():
        order = sorted(range(len(values)), key=values.__getitem__)
        rank = array("q", bytes(8 * len(values)))
        for place, position in enumerate(order):
            rank[position] = place
        orders[name] = order
        ranks[name] = rank
    return orders, ranks


def build_index(
    items: Sequence[ReviewQueueItem],
    kinds: Sequence[str],
    *,
    revision: str,
    held: frozenset[int],
    confidence_routing: str,
    confidence_threshold: int,
    clock: Callable[[], float] = time.monotonic,
) -> QueueIndex:
    """The index of ``items`` (the queue in its order) with their path change kinds."""

    started = clock()
    masks: list[int] = []
    decide: list[bool] = []
    awaits: list[bool] = []
    applied: list[bool] = []
    search: list[str] = []
    keys: dict[str, list[Any]] = {"file": [], "artist": [], "title": [], "album": []}
    confidence: list[float] = []
    for item, kind in zip(items, kinds, strict=True):
        pause_for_gui()  # 0.8.65: for a request the server is answering
        facts = row_facts(
            item,
            path_kind=kind,
            confidence_routing=confidence_routing,
            confidence_threshold=confidence_threshold,
        )
        masks.append(facts.mask)
        decide.append(facts.decide)
        awaits.append(facts.awaits_apply)
        applied.append(facts.applied)
        search.append(review_search_text(item))
        keys["file"].append((PureWindowsPath(item.path).name.casefold(), item.inventory_record_id))
        keys["artist"].append(((item.proposed_artist or "").casefold(), item.inventory_record_id))
        keys["title"].append(((item.proposed_title or "").casefold(), item.inventory_record_id))
        keys["album"].append(
            ((item.proposed_album or item.current_album or "").casefold(), item.inventory_record_id)
        )
        confidence.append(-1.0 if facts.shown is None else float(facts.shown))
    keys["confidence"] = [
        (value, items[n].inventory_record_id) for n, value in enumerate(confidence)
    ]
    facets = facets_of(
        masks,
        items,
        folders=[_folder_key(item.path) for item in items],
        decide=decide,
        awaits_apply=awaits,
        applied=applied,
    )
    orders, ranks = _sort_orders(keys)
    ids = array("q", (item.inventory_record_id for item in items))
    return QueueIndex(
        revision=revision,
        built_at=clock(),
        seconds=round(clock() - started, 3),
        ids=ids,
        position={record: position for position, record in enumerate(ids)},
        search=search,
        facets=facets,
        threshold_percent=confidence_threshold,
        keys=keys,
        orders=orders,
        ranks=ranks,
        held=held,
    )


def _index_in_worker(
    factory: Callable[[], Session],
    roots: tuple[str, ...],
    settings_values: dict[str, Any],
    routing: str,
    threshold: int,
    revision: str,
) -> dict[str, Any]:
    """In a worker process (``worker_reads.read_in_worker``): the queue index, packed as
    arrays, bytes and one joined text so it crosses back and unpacks in milliseconds."""

    from beatneat.config import UserSettings

    started = time.monotonic()
    settings = UserSettings(**settings_values)
    letters = None
    with factory() as session:
        items = IdentificationReviewRepository(session).list_full_queue(processes=1)
        held = read_review_list_facts(session).held
        if settings.review_garbled_letters:
            from beatneat.application.letter_filter import letter_bits

            letters = letter_bits(session, settings, items, pause=pause_for_gui)
    kinds = path_change_kinds(
        items,
        settings=settings,
        roots=tuple(Path(root) for root in roots),
        processes=1,
        pause=pause_for_gui,
    )
    index = build_index(
        items,
        [str(kind) for kind in kinds],
        revision=revision,
        held=held,
        confidence_routing=routing,
        confidence_threshold=threshold,
    )
    if letters is not None:
        index.facets.bits["issue:letters"] = letters
    return {
        "revision": revision,
        "seconds": round(time.monotonic() - started, 3),
        "ids": index.ids.tobytes(),
        "search": "\x00".join(index.search),
        "facets": index.facets,
        "threshold": threshold,
        "orders": {name: array("q", order).tobytes() for name, order in index.orders.items()},
        "ranks": {name: rank.tobytes() for name, rank in index.ranks.items()},
        "held": sorted(held),
    }


def _unpack_index(packed: dict[str, Any], *, clock: Callable[[], float]) -> QueueIndex:
    ids: array[int] = array("q")
    ids.frombytes(packed["ids"])
    position: dict[int, int] = {}
    for start in range(0, len(ids), 8_192):
        # In slices, so the event loop gets the interpreter between them.
        position.update(zip(ids[start : start + 8_192], range(start, start + 8_192), strict=False))
    search = packed["search"].split("\x00") if ids else []
    orders: dict[str, list[int]] = {}
    ranks: dict[str, array[int]] = {}
    for name, raw in packed["orders"].items():
        order: array[int] = array("q")
        order.frombytes(raw)
        orders[name] = order.tolist()
    for name, raw in packed["ranks"].items():
        rank: array[int] = array("q")
        rank.frombytes(raw)
        ranks[name] = rank
    return QueueIndex(
        revision=str(packed["revision"]),
        built_at=clock(),
        seconds=float(packed["seconds"]),
        ids=ids,
        position=position,
        search=search,
        facets=packed["facets"],
        threshold_percent=int(packed["threshold"]),
        orders=orders,
        ranks=ranks,
        held=frozenset(int(record) for record in packed["held"]),
    )


@dataclass(frozen=True, slots=True)
class PageResult:
    rows: list[dict[str, Any]]
    cursor: str | None
    revision: str
    source: str
    revision_changed: bool = False
    loading: bool = False


@dataclass(frozen=True, slots=True)
class Display:
    """How the browser names files: folder-relative names unless full paths are on."""

    full_paths: bool
    roots: tuple[Path, ...]

    def name(self, path: str) -> str:
        if self.full_paths:
            return path
        source = PureWindowsPath(path)
        for root in sorted(self.roots, key=lambda item: len(str(item)), reverse=True):
            try:
                return str(source.relative_to(PureWindowsPath(root)))
            except ValueError:
                continue
        return source.name


class ReviewReadModel:
    """Pages, counts and rows of the Review queue for browser sessions (see the module)."""

    def __init__(
        self,
        service: Any,
        *,
        settings: Callable[[], Any],
        refs: RefCodec,
        revision: ReviewRevision,
        clock: Callable[[], float] = time.monotonic,
        background: bool = True,
        reads: Callable[[], Session] | None = None,
        offload: bool = True,
    ) -> None:
        self._service = service
        self._settings = settings
        self.refs = refs
        self.revision = revision
        # Reads go through read-only connections of their own with a short busy timeout
        # (``reads``), never the service's writer pool.
        database = getattr(getattr(service, "paths", None), "database_path", None)
        self.reads: Callable[[], Session] = (
            read_session_factory(database, service.session_factory) if reads is None else reads
        )
        self._clock = clock
        self._background = background
        self._lock = threading.Lock()
        self._index: QueueIndex | None = None
        self._building = False
        # 0.8.65: when each browser request being answered began.
        self._answering: dict[object, float] = {}
        self._failed: str | None = None
        self._last_build = float("-inf")
        self._roots: tuple[Path, ...] | None = None
        # The newest kept list: the revision, the search and every track's id.
        self._kept: tuple[str, tuple[str, ...], tuple[int, ...]] | None = None
        self._walks: dict[str, tuple[str, int, float, tuple[array[float], array[int]]]] = {}
        self._walking: set[str] = set()
        self._kept_count: tuple[str, tuple[str, ...], int] | None = None
        self._database = None if database is None else str(database)
        # None: not decided yet; False: reads run here; True: in the reads' worker processes.
        self._offload: bool | None = None if offload else False
        self._held_pool = False
        self._settings_text: tuple[Any, str] | None = None

    # -- settings and roots ---------------------------------------------------------------------

    def roots(self) -> tuple[Path, ...]:
        if self._roots is None:
            with self.reads() as session:
                from beatneat.db.repositories import RootRepository

                self._roots = tuple(
                    Path(root.path) for root in RootRepository(session).list_roots()
                )
        return self._roots

    def display(self) -> Display:
        settings = self._settings()
        return Display(bool(getattr(settings, "browser_review_full_paths", False)), self.roots())

    def _routing(self) -> tuple[str, int]:
        settings = self._settings()
        routing = str(getattr(settings, "research_confidence_routing", "score"))
        return routing, int(confidence_threshold_of(settings))

    # -- the index --------------------------------------------------------------------------------

    def index_state(self) -> dict[str, object]:
        index = self._index
        return {
            "ready": index is not None,
            "building": self._building,
            "rows": None if index is None else index.rows,
            "seconds": None if index is None else index.seconds,
            "failed": self._failed,
        }

    def current_index(self) -> QueueIndex | None:
        """The index if it is ready (a stale one stays usable while a new one builds)."""

        index = self._index
        revision = self.revision.current()
        if (index is None or index.revision != revision) and self._background:
            self.ensure_index()
        return index

    def ensure_index(self) -> None:
        with self._lock:
            if self._building:
                return
            index = self._index
            if index is not None and self._clock() - self._last_build < REBUILD_SECONDS:
                return
            self._building = True
        thread = threading.Thread(
            target=self._build_safely, name="browser-review-index", daemon=True
        )
        thread.start()

    def build_now(self) -> QueueIndex:
        """Build the index on this thread (tests, the scale harness)."""

        with self._lock:
            self._building = True
        self._build_safely()
        index = self._index
        if index is None:
            raise RuntimeError(self._failed or "The queue index could not be built.")
        return index

    @contextlib.contextmanager
    def answering(self) -> Iterator[None]:
        """A browser request is answered in the block: an index build gives way to it."""

        token = object()
        self._answering[token] = time.monotonic()
        try:
            yield
        finally:
            self._answering.pop(token, None)

    def request_is_new(self) -> bool:
        """Whether a request of the browser's, or of the automation interfaces, that began a
        moment ago is being answered."""

        now = time.monotonic()
        if any(now - began < NEW_REQUEST_SECONDS for began in tuple(self._answering.values())):
            return True
        activity = getattr(self._service, "activity", None)
        return activity is not None and bool(activity.answering(NEW_REQUEST_SECONDS))

    def _build_safely(self) -> None:
        try:
            revision = self.revision.current()
            settings = self._settings()
            routing, threshold = self._routing()
            factory = self._service.session_factory
            with factory() as session:
                rows = int(session.scalar(text("SELECT max(rowid) FROM inventory_records")) or 0)
            # The whole build (the queue read, the path changes, each row's facts, the facets
            # and the orders) runs in a worker process of the whole reads' pool, so this
            # process's event loop keeps answering; only the compact result comes back. 0.8.65:
            # a small library is read here, and there the build gives way to requests.
            with giving_way_to_requests(self.request_is_new):
                packed = read_in_worker(
                    _index_in_worker,
                    factory,
                    (
                        tuple(str(root) for root in self.roots()),
                        settings.model_dump(mode="json"),
                        routing,
                        threshold,
                        revision,
                    ),
                    rows=rows,
                )
            index = _unpack_index(packed, clock=self._clock)
            if "issue:letters" in index.facets.bits:
                index.letter_policies = policies_of(settings), settings.research_punctuation
            self._index = index
            self._failed = None
        except Exception as error:  # the index is a convenience: pages fall back to reads
            self._failed = type(error).__name__
        finally:
            with self._lock:
                self._building = False
                self._last_build = self._clock()

    # -- pages ------------------------------------------------------------------------------------

    def _proof_ready(self, index: QueueIndex, revision: str, *, requested: bool) -> bool:
        # Settings changes do not bump the Review revision. An old proof could let a
        # prohibited spelling through, even with unchanged candidates and research.
        settings = self._settings()
        if not getattr(settings, "review_garbled_letters", False):
            return False
        if index.revision == revision and index.letter_policies == (
            policies_of(settings),
            settings.research_punctuation,
        ):
            return True
        if requested and self._background:
            self.ensure_index()
        return False

    def _check_letter_filter(self) -> None:
        settings = (
            self._settings.reload()
            if isinstance(self._settings, CachedSettings)
            else self._settings()
        )
        if not getattr(settings, "review_garbled_letters", False):
            raise ValueError("Turn on Garbled letters in Settings before using this filter.")

    def page(
        self,
        query: QueueQuery,
        *,
        cursor: str | None,
        limit: int = PAGE_SIZE,
        skipped: Sequence[int] = (),
    ) -> PageResult:
        if not 1 <= int(limit) <= MAX_PAGE_SIZE:
            raise ValueError("A page holds 1 to 100 rows.")
        letters = "issue:letters" in query.facets
        if letters:
            self._check_letter_filter()
        after = None if not cursor else Cursor.decode(cursor, query)
        revision = self.revision.current(force=True) if letters else self.revision.current()
        changed = after is not None and after.revision != revision
        if query.state == "kept":
            if letters:
                # Kept tracks left the proposals queue and cannot have this proof.
                return PageResult([], None, revision, "kept", changed)
            return self._kept_page(query, after, int(limit), revision, changed)
        if query.plain and not (skipped and query.state == "decide"):
            return self._database_page(query, after, int(limit), revision, changed)
        if query.state == "skipped" and not query.facets and not query.terms:
            return self._skipped_page(query, after, int(limit), revision, changed, skipped)
        index = self.current_index()
        if index is None or (letters and not self._proof_ready(index, revision, requested=True)):
            return PageResult([], None, revision, "index", changed, loading=True)
        return self._index_page(index, query, after, int(limit), revision, changed, skipped)

    def _candidates(
        self, state: str, *, below: tuple[float, int] | None, inclusive: bool, limit: int | None
    ) -> tuple[array[float], array[int]]:
        """Candidates a row of ``state`` can show, by confidence (highest first) and record:
        all of them, or the first ``limit`` at or below ``below`` (one C-level fetch of plain
        tuples, never ORM objects)."""

        listed = ", ".join(f"'{status}'" for status in _WALK_STATUSES[state])
        where = f"status IN ({listed})"
        parameters: tuple[object, ...] = ()
        if below is not None:
            if inclusive:
                where += " AND confidence_score <= ?"
                parameters = (below[0],)
            else:
                where += (
                    " AND (confidence_score < ?"
                    " OR (confidence_score = ? AND inventory_record_id > ?))"
                )
                parameters = (below[0], below[0], below[1])
        sql = (
            "SELECT confidence_score, inventory_record_id FROM identification_candidates "  # nosec B608
            f"WHERE {where} ORDER BY confidence_score DESC, inventory_record_id"
            + ("" if limit is None else f" LIMIT {int(limit)}")
        )
        with self.reads() as session:
            raw = session.connection().connection.dbapi_connection
            if raw is None:
                raise RuntimeError("The read connection is closed.")
            cursor = raw.cursor()
            started = time.perf_counter()
            try:
                cursor.execute(sql, parameters)
                rows = cursor.fetchall()
            finally:
                cursor.close()
                note_raw_sql(time.perf_counter() - started)
        return array("d", [row[0] for row in rows]), array("q", [row[1] for row in rows])

    def _walk(self, state: str) -> tuple[array[float], array[int]] | None:
        """The kept walk of ``state`` (see ``warm_walk``), else None before the first one.

        Every candidate a row of ``state`` can show, by confidence: a row ranks by one of its
        record's candidates, so walking from a cursor down meets every row that can follow it.
        Decisions only move candidates between the statuses a walk holds; when research adds
        candidates (the largest candidate row moved) the walk is read again in the background
        while the kept one keeps serving, for at most ``WALK_SECONDS`` between checks.
        """

        with self._lock:
            cached = self._walks.get(state)
        if cached is None:
            return None
        built_marker, _built_local, checked_at, walk = cached
        if self._clock() - checked_at >= WALK_SECONDS:
            if self._candidate_marker() != built_marker:
                self._ensure_walk(state)
            else:
                with self._lock:
                    self._walks[state] = (built_marker, 0, self._clock(), walk)
        return walk

    def _candidate_marker(self) -> str:
        with self.reads() as session:
            return str(session.scalar(text("SELECT max(rowid) FROM identification_candidates")))

    def warm_walk(self, state: str = "decide") -> None:
        """Keep the whole walk of ``state`` (about a second at 300,000 tracks)."""

        marker = self._candidate_marker()
        walk = self._candidates(state, below=None, inclusive=True, limit=None)
        with self._lock:
            self._walks[state] = (marker, 0, self._clock(), walk)

    def _ensure_walk(self, state: str) -> None:
        with self._lock:
            if state in self._walking:
                return
            self._walking.add(state)

        def build() -> None:
            try:
                self.warm_walk(state)
            except Exception:  # nosec B110 # the walk is a convenience: pages read prefixes
                pass
            finally:
                with self._lock:
                    self._walking.discard(state)

        if self._background:
            threading.Thread(target=build, name="browser-review-walk", daemon=True).start()
        else:
            build()

    def warm(self) -> None:
        """What a first page needs, ready before the first browser asks (the server's start):
        the genre spellings the projection uses and the walk of the default state."""

        with self.reads() as session:
            _ = IdentificationReviewRepository(session)._genres
        self.warm_walk("decide")
        self.warm_workers()

    def _keyset_items(
        self,
        repository: IdentificationReviewRepository,
        state: str,
        after: tuple[float, int] | None,
        count: int,
    ) -> list[ReviewQueueItem]:
        """The first ``count`` rows of ``state`` after ``after`` in the queue's order, exact.

        The rows' order is their shown candidate's confidence, then the record. Candidates are
        walked by confidence from the cursor down (the kept walk, or prefixes of it read with a
        bounded top-N query while it is being built); each newly met record's order key is read
        by id, in chunks (an indexed read of the shared projection, without projecting the
        rows), until ``count`` rows are known to rank above every record not met yet (a record
        not met has no candidate above the walk's position, so its row cannot rank higher).
        Only those rows are then projected. Never the whole projection, never an offset.
        """

        walk = self._walk(state)
        if walk is None:
            self._ensure_walk(state)
            scores, records = self._candidates(
                state, below=after, inclusive=True, limit=_PREFIX_ROWS
            )
            complete = len(scores) < _PREFIX_ROWS
        else:
            scores, records = walk
            complete = True
        position = 0
        if walk is not None and after is not None:
            # The walk descends: skip the candidates above the cursor's confidence.
            position = _first_at_or_below(scores, after[0])
        keys: list[tuple[float, int]] = []
        met: set[int] = set()

        def ranks_after(key: tuple[float, int]) -> bool:
            return after is None or (-key[0], key[1]) > (-after[0], after[1])

        while True:
            chunk: list[int] = []
            while position < len(records) and len(chunk) < _WALK_CHUNK:
                record = records[position]
                position += 1
                if record not in met:
                    met.add(record)
                    chunk.append(record)
            if chunk:
                keys.extend(
                    key
                    for key in repository.queue_keys(state=state, record_ids=chunk)
                    if ranks_after(key)
                )
                keys.sort(key=lambda key: (-key[0], key[1]))
                del keys[count:]
            if position >= len(records):
                if complete or not len(records):
                    break
                # A prefix ended: unseen candidates rank at most as its last one.
                if len(keys) >= count and keys[count - 1][0] > scores[-1]:
                    break
                last = (scores[-1], records[-1])
                scores, records = self._candidates(
                    state, below=last, inclusive=False, limit=_PREFIX_ROWS
                )
                complete = len(scores) < _PREFIX_ROWS
                position = 0
                continue
            if len(keys) >= count and keys[count - 1][0] > scores[position]:
                break
        if not keys:
            return []
        items = repository.list_queue_page(
            limit=len(keys), state=state, record_ids=[record for _score, record in keys]
        )
        items.sort(key=_queue_key)
        return items[:count]

    def _database_page(
        self,
        query: QueueQuery,
        after: Cursor | None,
        limit: int,
        revision: str,
        changed: bool,
    ) -> PageResult:
        offloaded = self._remote("page", query, after, limit, revision, changed)
        if offloaded is not None:
            return PageResult(
                self._with_refs(offloaded.rows),
                offloaded.cursor,
                offloaded.revision,
                offloaded.source,
                offloaded.revision_changed,
                offloaded.loading,
            )
        return self._database_page_here(query, after, limit, revision, changed)

    def _database_page_here(
        self,
        query: QueueQuery,
        after: Cursor | None,
        limit: int,
        revision: str,
        changed: bool,
    ) -> PageResult:
        key = None if after is None else (float(after.key), after.record_id)
        settings = self._settings()
        roots = self.roots()
        rows: list[dict[str, Any]] = []
        shown: list[ReviewQueueItem] = []
        last: ReviewQueueItem | None = None
        more = False
        with self.reads() as session:
            repository = IdentificationReviewRepository(session)
            # Bound the second read to the newest undone proposals. Scanning every
            # applied track to find one Undo can otherwise stall a large queue.
            from beatneat.db.undone_applies import all_undone_candidates

            undone = tuple(all_undone_candidates(session)) if query.state == "decide" else ()
            while True:
                batch = (
                    repository.list_queue_page(limit=limit + 1, after=key, state="approved")
                    if query.state == "approved"
                    else self._keyset_items(repository, query.state, key, limit + 1)
                )
                if undone:
                    restored = repository.list_queue_page(
                        limit=limit + 1, after=key, state="applied", candidate_ids=undone
                    )
                    batch = sorted(
                        [*batch, *restored],
                        key=lambda row: (-row.confidence_score, row.inventory_record_id),
                    )[: limit + 1]
                for item in batch:
                    if len(rows) == limit:
                        more = True
                        break
                    key = (item.confidence_score, item.inventory_record_id)
                    kind = review_item_path_change_kind(
                        item, settings=settings, available_roots=roots
                    )
                    rendered = self._row(item, kind)
                    last = item
                    if query.state == "decide" and not rendered["decidable"]:
                        continue
                    if query.state == "applied" and item.apply_undone:
                        continue
                    rows.append(rendered)
                    shown.append(item)
                if more or len(batch) <= limit:
                    break
        cursor = None
        if more and last is not None:
            cursor = Cursor(
                query.digest(), revision, last.confidence_score, last.inventory_record_id
            ).encode()
        return PageResult(self._finish(rows, shown), cursor, revision, "database", changed)

    def rows_for(self, record_ids: Sequence[int]) -> dict[int, ReviewQueueItem]:
        if not record_ids:
            return {}
        offloaded = self._remote("items", list(record_ids))
        if offloaded is not None:
            return dict(offloaded)
        return self._rows_for_here(record_ids)

    def _rows_for_here(self, record_ids: Sequence[int]) -> dict[int, ReviewQueueItem]:
        with self.reads() as session:
            repository = IdentificationReviewRepository(session)
            items = repository.list_queue_for_inventory(tuple(record_ids))
        return {item.inventory_record_id: item for item in items}

    def _skipped_page(
        self,
        query: QueueQuery,
        after: Cursor | None,
        limit: int,
        revision: str,
        changed: bool,
        skipped: Sequence[int],
    ) -> PageResult:
        ordered = list(dict.fromkeys(int(item) for item in skipped))
        start = 0
        if after is not None and after.record_id in ordered:
            start = ordered.index(after.record_id) + 1
        chosen = ordered[start : start + limit + 1]
        rows = [
            row
            for row in self.rendered(chosen[:limit])
            if row.get("decidable") and not row.get("_apply_undone")
        ]
        cursor = None
        if len(chosen) > limit:
            cursor = Cursor(query.digest(), revision, 0, chosen[limit - 1]).encode()
        return PageResult(rows, cursor, revision, "session", changed)

    def _index_page(
        self,
        index: QueueIndex,
        query: QueueQuery,
        after: Cursor | None,
        limit: int,
        revision: str,
        changed: bool,
        skipped: Sequence[int],
    ) -> PageResult:
        bits = self.query_bits(index, query, skipped)
        positions = self._ordered(index, query, bits)
        start = 0
        if after is not None:
            start = self._after(index, query, positions, after)
        chosen = positions[start : start + limit + 1]
        record_ids = [int(index.ids[position]) for position in chosen[:limit]]
        rows = self.rendered(record_ids)
        cursor = None
        if len(chosen) > limit and record_ids:
            last = chosen[limit - 1]
            cursor = Cursor(
                query.digest(), revision, self._key_of(index, query, last), record_ids[-1]
            ).encode()
        source = "index" if index.revision == revision else "index_refreshing"
        return PageResult(rows, cursor, revision, source, changed)

    def _dynamic(self, index: QueueIndex, query: QueueQuery, skipped: Sequence[int]) -> Any:
        return ReviewDynamic(
            threshold_percent=index.threshold_percent,
            held=index.held_bits(),
            skipped=index.skipped_bits(skipped),
            search=index.search_bits(query.terms),
        )

    def query_bits(self, index: QueueIndex, query: QueueQuery, skipped: Sequence[int]) -> int:
        dynamic = self._dynamic(index, query, skipped)
        return query_bits(
            index.facets, ReviewQuery(query.state, query.facets, query.terms), dynamic
        )

    @staticmethod
    def _ordered(index: QueueIndex, query: QueueQuery, bits: int) -> list[int]:
        if query.sort == "queue":
            positions = sources_of(bits)
            return positions[::-1] if query.descending else positions
        if bits <= 0:
            return []
        order = index.orders[query.sort]
        flags = _flags(bits, index.rows)
        ordered = list(compress(order, map(flags.__getitem__, order)))
        if query.sort == "confidence":
            # Highest first is the natural reading of a confidence order.
            ordered.reverse()
        return ordered[::-1] if query.descending else ordered

    def _key_of(self, index: QueueIndex, query: QueueQuery, position: int) -> float | str:
        if query.sort == "queue":
            return float(position)
        return float(index.ranks[query.sort][position])

    def _after(
        self, index: QueueIndex, query: QueueQuery, positions: list[int], after: Cursor
    ) -> int:
        """Where the page after ``after`` starts: the row's place now, else its old place."""

        place = index.position.get(after.record_id)
        if place is not None:
            with contextlib.suppress(ValueError):
                return positions.index(place) + 1
        if query.sort == "queue":
            keys = positions[::-1] if query.descending else positions
            # Keys ascend in queue order; a removed row's successor is the next higher place.
            if query.descending:
                return sum(1 for value in keys if value > float(after.key))
            return bisect_right(keys, float(after.key))
        rank = index.ranks[query.sort]
        target = float(after.key)
        return sum(1 for position in positions if rank[position] <= target) if positions else 0

    # -- kept ---------------------------------------------------------------------------------

    def _kept_page(
        self,
        query: QueueQuery,
        after: Cursor | None,
        limit: int,
        revision: str,
        changed: bool,
    ) -> PageResult:
        with self.reads() as session:
            cached = self._kept
            if cached is None or cached[:2] != (revision, query.terms):
                # 0.9.10: the database searches, so every kept track is found and none is lost
                # beyond a limit. Each page reads its own rows.
                cached = (revision, query.terms, kept_track_ids(session, query.terms))
                self._kept = cached
            ids = cached[2]
            start = 0
            if after is not None and after.record_id in ids:
                start = ids.index(after.record_id) + 1
            tracks = read_kept_tracks(session, ids=ids[start : start + limit])
        display = self.display()
        rows = [
            {
                "ref": self.refs.row(track.inventory_record_id),
                "file": display.name(track.path),
                "artist": track.artist or "",
                "title": track.title or "",
                "album": track.album or "",
                "confidence": None,
                "state": "Kept as is",
                "recording_check_pending": track.reason in RECORDING_CHECK_REASONS,
                "tone": "neutral",
                "changes": "No changes",
                "evidence": "",
                "reason": track.reason or "",
                "kept_at": None if track.kept_at is None else track.kept_at.isoformat(),
                "decidable": False,
                "_path": track.path,
                "_candidate_id": None,
                "_record_id": track.inventory_record_id,
            }
            for track in tracks
        ]
        cursor = None
        if len(ids) > start + limit:
            cursor = Cursor(query.digest(), revision, 0, ids[start + limit - 1]).encode()
        return PageResult(rows, cursor, revision, "kept", changed)

    def _kept_total(self, revision: str, terms: tuple[str, ...]) -> int:
        listed = self._kept
        if listed is not None and listed[:2] == (revision, terms):
            return len(listed[2])
        cached = self._kept_count
        if cached is None or cached[:2] != (revision, terms):
            with self.reads() as session:
                cached = (revision, terms, count_kept_tracks(session, terms))
            self._kept_count = cached
        return cached[2]

    # -- counts ---------------------------------------------------------------------------------

    def counts(self, query: QueueQuery, skipped: Sequence[int]) -> dict[str, object]:
        """Every state's and filter's count under the other filters (``loading`` until the
        index is ready)."""

        letters = "issue:letters" in query.facets
        if letters:
            self._check_letter_filter()
        revision = self.revision.current(force=True) if letters else self.revision.current()
        index = self.current_index()
        ready = index is not None and self._proof_ready(index, revision, requested=letters)
        if index is None or (letters and not ready):
            return {"loading": True, "index": self.index_state()}
        dynamic = self._dynamic(index, query, skipped)
        counts = counts_for(
            index.facets, ReviewQuery(query.state, query.facets, query.terms), dynamic
        )
        if not ready:
            counts.pop("issue:letters", None)
        # 0.9.10: the ones the search leaves, as in every other state.
        kept = 0 if "issue:letters" in query.facets else self._kept_total(revision, query.terms)
        counts["state:kept"] = kept
        if query.state == "kept":
            counts["shown"] = kept
        return {
            "loading": False,
            "counts": counts,
            "revision": index.revision,
            "current": index.revision == self.revision.current(),
            "index": self.index_state(),
        }

    def selection_bits_of(self, refs: Sequence[str]) -> list[int]:
        return [self.refs.row_id(ref) for ref in refs]

    # -- one row ----------------------------------------------------------------------------------

    def _row(self, item: ReviewQueueItem, kind: str) -> dict[str, Any]:
        routing, threshold = self._routing()
        facts = row_facts(
            item, path_kind=kind, confidence_routing=routing, confidence_threshold=threshold
        )
        display = self.display()
        albums = tuple(
            dict.fromkeys(value for value in (item.current_album, item.proposed_album) if value)
        )
        percent = mask_percent(facts.mask)
        return {
            "ref": self.refs.row(item.inventory_record_id),
            "file": display.name(item.path),
            "artist": item.proposed_artist or "",
            "title": item.proposed_title or "",
            "album": " → ".join(albums) if albums else "",
            "confidence": percent,
            "state": facts.state_word,
            "tone": facts.tone,
            "changes": changes_text(facts.mask, kind),
            "evidence": evidence_text(facts.mask),
            "damaged": bool(item.damaged_source),
            "approval_warnings": list(approval_warnings(item)),
            "undone_at": item.undone_at.isoformat() if item.undone_at else None,
            "recording_check_pending": item.recording_check_pending,
            # 0.8.64: the desktop's Integrity badge (a damaged source, or a saved audio check
            # from an older version: "Checked by an older version: check again"), else None.
            "outdated": bool(item.integrity_outdated),
            "integrity": review_damage_badge(item),
            "needs_you": bool(item.damaged_source or facts.attention),
            "decidable": facts.decide,
            "_apply_undone": item.apply_undone,
            "approved": item.review_state == ReviewState.APPROVED.value
            and item.candidate_status != "applied",
            "_awaits_apply": facts.awaits_apply,
            "_low": percent is None or percent < threshold,
            "_path": item.path,
            "_candidate_id": item.top_candidate_id,
            "_record_id": item.inventory_record_id,
        }

    def _finish(
        self, rows: list[dict[str, Any]], items: Sequence[ReviewQueueItem]
    ) -> list[dict[str, Any]]:
        """The rows with their decision preconditions (two indexed reads for the page)."""

        if items:
            with self.reads() as session:
                found = preconditions_of(session, items)
            for row in rows:
                row["precondition"] = found.get(int(row["_record_id"]))
        return rows

    def rendered(self, record_ids: Sequence[int]) -> list[dict[str, Any]]:
        """The rows of ``record_ids`` as a page shows them, in that order, with their
        preconditions (read and drawn in the reads' worker processes when they serve)."""

        if not record_ids:
            return []
        offloaded = self._remote("rendered", list(record_ids))
        if offloaded is not None:
            return self._with_refs(list(offloaded))
        return self._rendered_here(record_ids)

    def _rendered_here(self, record_ids: Sequence[int]) -> list[dict[str, Any]]:
        found = self._rows_for_here(record_ids)
        settings = self._settings()
        roots = self.roots()
        rows = []
        shown = []
        for record in record_ids:
            item = found.get(record)
            if item is None:
                continue
            kind = review_item_path_change_kind(item, settings=settings, available_roots=roots)
            row = self._row(item, kind)
            row["_review_state"] = item.review_state
            rows.append(row)
            shown.append(item)
        return self._finish(rows, shown)

    def _with_refs(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Rows drawn elsewhere get this process's references."""

        for row in rows:
            if "_record_id" in row:
                row["ref"] = self.refs.row(int(row["_record_id"]))
        return rows

    # -- the reads' worker processes -------------------------------------------------------------

    def _remote(self, name: str, *args: Any) -> Any:
        """``name``'s answer from a reads' worker process, or None to read here.

        A large library's reads run in two worker processes of their own (``READ_WORKERS``):
        a request then waits on a pipe, not on this process's interpreter lock, which the
        server's own work (research, writes) may hold. A worker that cannot answer within
        ``READ_TASK_SECONDS`` makes the request answer busy."""

        executor = self._executor()
        if executor is None:
            return None
        future = executor.submit(
            _remote_read,
            self._database,
            self._settings_json(),
            tuple(str(root) for root in self.roots()),
            self.revision.current(),
            self.revision.local,
            name,
            args,
        )
        try:
            return future.result(timeout=READ_TASK_SECONDS)
        except FutureTimeout:
            future.cancel()
            raise ReadsBusy from None
        except BrokenExecutor:
            self._offload = False
            return None

    def _settings_json(self) -> str:
        settings = self._settings()
        cached = self._settings_text
        if cached is None or cached[0] is not settings:
            cached = (settings, settings.model_dump_json())
            self._settings_text = cached
        return cached[1]

    def _executor(self) -> Any:
        if self._offload is False or self._database is None:
            return None
        if self._offload is None:
            from beatneat.application.parallel_work import (
                configured_worker_processes,
                in_worker_process,
            )
            from beatneat.application.worker_reads import MINIMUM_ROWS

            with self.reads() as session:
                rows = int(session.scalar(text("SELECT max(rowid) FROM inventory_records")) or 0)
            self._offload = (
                rows >= MINIMUM_ROWS
                and not in_worker_process()
                and configured_worker_processes() > 1
            )
            if not self._offload:
                return None
        executor = READ_WORKERS.acquire(READ_WORKER_PROCESSES)
        if executor is None:
            self._offload = False
            return None
        # The pool is shared by every request: the use counted here is never given back.
        with self._lock:
            if self._held_pool:
                READ_WORKERS.release(executor)
            self._held_pool = True
        return executor

    def warm_workers(self) -> None:
        """Warm each reads' worker process (its imports, genre spellings and walk)."""

        executor = self._executor()
        if executor is None:
            return
        futures = [
            executor.submit(
                _remote_read,
                self._database,
                self._settings_json(),
                tuple(str(root) for root in self.roots()),
                self.revision.current(),
                self.revision.local,
                "warm",
                (),
            )
            for _worker in range(READ_WORKER_PROCESSES)
        ]
        for future in futures:
            with contextlib.suppress(Exception):
                future.result(timeout=120)

    def item(self, record_id: int) -> ReviewQueueItem | None:
        return self.rows_for([record_id]).get(record_id)

    def row_document(self, item: ReviewQueueItem) -> dict[str, Any]:
        """One row as a page shows it, with its precondition and internal fields."""

        settings = self._settings()
        kind = review_item_path_change_kind(item, settings=settings, available_roots=self.roots())
        return self._finish([self._row(item, kind)], [item])[0]


# The reads' worker processes (``ReviewReadModel._remote``).
READ_WORKERS: Final = WorkerPool(below_normal_priority=False)
READ_WORKER_PROCESSES: Final = 2
READ_TASK_SECONDS: Final = 10.0
_WORKER_MODELS: dict[str, ReviewReadModel] = {}
_WORKER_SETTINGS: dict[str, Any] = {}


class _WorkerRevision:
    """The server's revision, as the request that asked carried it."""

    def __init__(self) -> None:
        self.value = "0"
        self.local = 0

    def current(self) -> str:
        return self.value

    def bump(self) -> None:
        self.local += 1


def _remote_read(
    database: str,
    settings_json: str,
    roots: tuple[str, ...],
    revision: str,
    local: int,
    name: str,
    args: tuple[Any, ...],
) -> Any:
    """In a reads' worker process: one read, with this process's own read-only connections,
    walk and genre spellings (kept between requests)."""

    from types import SimpleNamespace

    from beatneat.config import UserSettings

    settings = _WORKER_SETTINGS.get(settings_json)
    if settings is None:
        _WORKER_SETTINGS.clear()
        settings = UserSettings.model_validate_json(settings_json)
        _WORKER_SETTINGS[settings_json] = settings
    model = _WORKER_MODELS.get(database)
    if model is None:
        reads = read_session_factory(Path(database), None)
        service = SimpleNamespace(paths=SimpleNamespace(database_path=None), session_factory=reads)
        model = ReviewReadModel(
            service,
            settings=lambda: _WORKER_SETTINGS.get("current"),
            refs=RefCodec(),
            revision=_WorkerRevision(),  # type: ignore[arg-type]
            reads=reads,
            offload=False,
        )
        _WORKER_MODELS[database] = model
    _WORKER_SETTINGS["current"] = settings
    model._roots = tuple(Path(root) for root in roots)
    worker_revision = model.revision
    worker_revision.value = revision  # type: ignore[attr-defined]
    worker_revision.local = local  # type: ignore[misc]
    if name == "page":
        return model._database_page_here(*args)
    if name == "items":
        return model._rows_for_here(*args)
    if name == "rendered":
        return model._rendered_here(*args)
    if name == "warm":
        with model.reads() as session:
            _ = IdentificationReviewRepository(session)._genres
        model.warm_walk("decide")
        return None
    raise ValueError(f"Unknown read {name}.")


def _queue_key(item: ReviewQueueItem) -> tuple[float, int]:
    return (-item.confidence_score, item.inventory_record_id)


def _first_at_or_below(scores: array[float], value: float) -> int:
    """The first position of a descending ``scores`` whose score is at most ``value``."""

    low, high = 0, len(scores)
    while low < high:
        middle = (low + high) // 2
        if scores[middle] > value:
            low = middle + 1
        else:
            high = middle
    return low


_FROM_ASCII: Final = bytes.maketrans(b"01", b"\x00\x01")


def _flags(bits: int, rows: int) -> bytes:
    """One 0/1 byte per row from a bit set (bit ``n`` is row ``n``), in C."""

    flags = format(bits, "b").encode()[::-1].translate(_FROM_ASCII)
    return flags + bytes(max(0, rows - len(flags)))


def public_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows without their internal fields (the browser never gets a path or an id)."""

    return _public(rows)


def _public(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in row.items() if not key.startswith("_")} for row in rows]


def facet_bit(key: str) -> int | None:
    return BITS.get(key)


__all__ = [
    "MAX_PAGE_SIZE",
    "PAGE_SIZE",
    "SORTS",
    "STATES",
    "CachedSettings",
    "Cursor",
    "Display",
    "PageResult",
    "QueueIndex",
    "QueueQuery",
    "RefCodec",
    "ReviewReadModel",
    "ReviewRevision",
    "RowFacts",
    "StaleReference",
    "build_index",
    "public_rows",
    "review_markers",
    "row_facts",
]
