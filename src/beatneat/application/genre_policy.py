"""The genre policy a decision applies, with the library's canonical spellings (0.8.21
(0.8.21; rulings dm and dn).

``genre_policy(session, settings)`` returns the ``domain.genre_policy.GenrePolicy`` of the saved
settings: the junk genres (``junk_genres``) and, under ``genre_spelling`` = ``most_common``, the
canonical spelling of each genre: the most common spelling among the current files' values with
the same key (junk values never count). The counts are one grouped read of the inventory, kept
for :data:`CACHE_SECONDS` per database so the many proposal and write paths that ask do not read
it again and again; ``forget_spellings`` drops them (the genre repair does after each batch).
0.8.33 (part RA): counts asked for after :data:`REFRESH_AHEAD_SECONDS` are read again on a daemon
thread, so the next caller finds them fresh instead of reading every file's genre itself (Review's
selection waited 28 s for it on production); ``IdentificationReviewRepository`` asks for them
only when it carries a genre.

``canonical_genre_map(session, settings)`` exposes the map for Analytics (a genre group's label is
its canonical spelling).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from contextlib import suppress
from typing import Any, Final
from weakref import WeakKeyDictionary

from sqlalchemy import Engine, func, select, true
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import library_files, library_filter
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_policy import (
    GenrePolicy,
    canonical_spellings,
    is_junk_genre,
    junk_keys,
)
from beatneat.domain.library import InventoryFilter

CACHE_SECONDS: Final = 120.0
# 0.8.33: counts older than this are read again in the background when they are asked for.
REFRESH_AHEAD_SECONDS: Final = 60.0
_LOCK = threading.Lock()
# The junk list and your library's folders (0.9.10: a folder taken off loses its votes at once).
type _Counted = tuple[frozenset[str], InventoryFilter]
# Per database engine (a weak key: a closed engine's counts go with it).
_CACHE: WeakKeyDictionary[Any, dict[_Counted, tuple[float, dict[str, int]]]] = WeakKeyDictionary()
# The background reads running (by engine id), and when the counts were last forgotten.
_REFRESHING: set[tuple[int, _Counted]] = set()
_FORGOTTEN_AT: list[float] = [0.0]
# The policies last made, each with the counts and the genre settings it was made from (0.8.65):
# every Review page asked for one and worked out each genre's canonical spelling again.
_POLICIES: list[tuple[dict[str, int], tuple[object, ...], GenrePolicy]] = []
_POLICIES_KEPT: Final = 4
_POLICY_SETTINGS: Final = (
    "junk_genres",
    "genre_spelling",
    "genre_values",
    "genre_descriptors",
    "genre_merges",
    "genre_descriptor_values",
    "genre_content_labels",
)


def _engine_of(session: Session) -> Any:
    try:
        return session.get_bind()
    except Exception:  # an unbound session: no cache
        return None


def library_genre_counts(session: Session, junk: frozenset[str]) -> dict[str, int]:
    """Every current file's genre value with its file count, junk values left out."""

    # 0.8.36 part LM: each genre of a track counts (``genres``); a row read before 0.8.36
    # counts its first genre.
    record = InventoryRecordModel
    each = func.json_each(record.genres).table_valued("value").alias("genre_each")
    genre = func.coalesce(each.c.value, record.genre)
    rows = session.execute(
        select(genre, func.count())
        .select_from(record)
        .outerjoin(each, true())
        .where(record.status == "ok", genre.is_not(None), *library_files(session))
        .group_by(genre)
    ).all()
    return {
        str(genre): int(count)
        for genre, count in rows
        if genre is not None and str(genre).strip() and not is_junk_genre(str(genre), junk)
    }


def cached_genre_counts(session: Session, junk: frozenset[str]) -> dict[str, int]:
    engine = _engine_of(session)
    now = time.monotonic()
    counted = (junk, library_filter(session))
    if engine is not None:
        with _LOCK:
            cached = _CACHE.get(engine, {}).get(counted)
            if cached is not None and now - cached[0] < CACHE_SECONDS:
                if now - cached[0] >= REFRESH_AHEAD_SECONDS:
                    _refresh_in_background(engine, counted)
                return cached[1]
    counts = library_genre_counts(session, junk)
    if engine is not None:
        _remember(engine, counted, now, counts)
    return counts


def _remember(engine: Any, counted: _Counted, read_at: float, counts: dict[str, int]) -> None:
    # An engine that cannot be weakly referenced is simply not cached. A read that began before
    # the counts were forgotten (``forget_spellings``) or before a newer read is not kept.
    with _LOCK, suppress(TypeError):
        current = _CACHE.get(engine, {}).get(counted)
        if read_at < _FORGOTTEN_AT[0] or (current is not None and current[0] > read_at):
            return
        _CACHE.setdefault(engine, {})[counted] = (read_at, counts)


def _refresh_in_background(engine: Any, counted: _Counted) -> None:
    """0.8.33 (part RA): read the counts again on a daemon thread before they expire, so the
    next caller (Review's reads, an approval) never waits for the full-library read (28 s on
    production when it expired under a Review click). Called with ``_LOCK`` held; one read per
    database and what is counted at a time. Every caller still gets counts at most
    :data:`CACHE_SECONDS` old, as before."""

    key = (id(engine), counted)
    if key in _REFRESHING or not isinstance(engine, Engine):
        return
    _REFRESHING.add(key)

    def refresh() -> None:
        try:
            # A failed refresh leaves the counts as they were; the next caller reads them
            # itself, as before.
            with suppress(Exception):
                started = time.monotonic()
                with Session(engine) as session:
                    found = (counted[0], library_filter(session))
                    counts = library_genre_counts(session, counted[0])
                _remember(engine, found, started, counts)
        finally:
            with _LOCK:
                _REFRESHING.discard(key)

    threading.Thread(target=refresh, name="mp3-cleaner-genre-counts", daemon=True).start()


def forget_spellings() -> None:
    """Drop the cached counts (after a write changed genres)."""

    with _LOCK:
        _CACHE.clear()
        _POLICIES.clear()
        _FORGOTTEN_AT[0] = time.monotonic()


def _policy_settings(settings: Any) -> tuple[object, ...]:
    """Every setting a policy is made from, copied: a saved list may be changed in place."""

    values = (getattr(settings, name, None) for name in _POLICY_SETTINGS)
    return tuple(tuple(value) if isinstance(value, list) else value for value in values)


def genre_policy(session: Session | None, settings: Any) -> GenrePolicy:
    """The saved settings' policy; the canonical spellings need a session (``None``: none)."""

    junk = junk_keys(getattr(settings, "junk_genres", ("BadMusic",)))
    spelling = getattr(settings, "genre_spelling", "most_common")
    if session is None or spelling != "most_common":
        return GenrePolicy.from_settings(settings, {})
    try:
        counts = cached_genre_counts(session, junk)
    except Exception:  # a database without the inventory (a fresh test schema)
        return GenrePolicy.from_settings(settings, {})
    made_from = _policy_settings(settings)
    with _LOCK:
        for known, known_settings, policy in _POLICIES:
            if known is counts and known_settings == made_from:
                return policy
    rules = GenrePolicy.from_settings(settings)
    # Spellings are counted after the merges, so a merged name ("Children's" from
    # "Children's Music" and "Children'S Music") takes its most common spelling too.
    merged: dict[str, int] = {}
    for value, count in counts.items():
        name = value if rules.is_content_label(value) else rules.merges.merged(value) or value
        merged[name] = merged.get(name, 0) + count
    policy = GenrePolicy.from_settings(settings, canonical_spellings(merged))
    with _LOCK:
        _POLICIES.insert(0, (counts, made_from, policy))
        del _POLICIES[_POLICIES_KEPT:]
    return policy


def genre_policy_for(session_factory: Any, settings: Any) -> GenrePolicy:
    """``genre_policy`` with a session of its own."""

    if session_factory is None:
        return genre_policy(None, settings)
    with session_factory() as session:
        return genre_policy(session, settings)


def review_written_genre(
    policy: GenrePolicy, approved: str | None, current: str | None, *, field_policy: str
) -> str | None:
    """The genre a Review Apply writes for an approval's genre (0.8.62: the one rule of the
    desktop's Apply and the automation service's).

    Ruling (dm): the approval's real genre, else the file's real genre; a junk genre is never
    carried (``GenrePolicy.carried``). 0.8.37 (part RP): a genre the field policy keeps
    (``field_policy_genre`` other than ``propose``) is the file's own, exactly; the policy wins
    over the junk-genre rule. Example (production, 2026-11-29): a file tagged "BadMusic" whose
    approval recorded no genre. The desktop wrote the file's "BadMusic" (approval or file), the
    write's durable Review authority refused it (the approval writes no genre), and a Bulk Apply
    of 32 files stopped at that file. Now it writes no genre, as the approval says.
    """

    from beatneat.application.metadata_comparison import metadata_values_differ

    if field_policy != "propose" and not metadata_values_differ(approved, current):
        return current
    return policy.carried(approved, current)


def canonical_genre_map(session: Session, settings: Any) -> dict[str, str]:
    """For Analytics: genre key -> its canonical spelling (empty under ``leave``)."""

    policy = genre_policy(session, settings)
    return dict(policy.canonical) if policy.spelling == "most_common" else {}


def classification_document(value: str | None, policy: GenrePolicy) -> dict[str, Any]:
    found = policy.classify(value)
    return {
        "value": value,
        "category": found.category,
        "target": found.target,
        "values": list(found.values),
        "needs_several": found.needs_several,
        "note": found.note,
    }


def classify_document(
    session_factory: Any,
    settings: Any,
    *,
    values: Sequence[str] | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict[str, Any]:
    """``library.genres.classify``: the named values, or every current genre value with its file
    count, each with its category and target; plus the canonical spellings."""

    if values is not None and not 1 <= len(values) <= 1_000:
        raise ValueError("values names 1-1,000 genre values.")
    if not 1 <= limit <= 5_000 or offset < 0:
        raise ValueError("A genre page holds 1-5,000 values.")
    with session_factory() as session:
        policy = genre_policy(session, settings)
        if values is None:
            rows = session.execute(
                select(InventoryRecordModel.genre, func.count())
                # 0.9.10: your library's files whose tags were read, as Library and Statistics
                # count them.
                .where(InventoryRecordModel.metadata_state == "read", *library_files(session))
                .group_by(InventoryRecordModel.genre)
                .order_by(func.count().desc())
            ).all()
            counted = [(None if genre is None else str(genre), int(count)) for genre, count in rows]
        else:
            counted = [(value, 0) for value in values]
    items = [
        {**classification_document(value, policy), **({"files": count} if values is None else {})}
        for value, count in counted
    ]
    categories: dict[str, int] = {}
    for item, (_value, count) in zip(items, counted, strict=True):
        categories[item["category"]] = categories.get(item["category"], 0) + (
            count if values is None else 1
        )
    return {
        "total": len(items),
        "items": items[offset : offset + limit],
        "limit": limit,
        "offset": offset,
        "by_category": dict(sorted(categories.items())),
        "canonical": dict(policy.canonical) if policy.spelling == "most_common" else {},
        "settings": {
            "junk_genres": list(getattr(settings, "junk_genres", ())),
            "genre_spelling": policy.spelling,
            "genre_values": policy.values,
            "genre_descriptors": policy.descriptor_mode,
        },
    }


__all__ = [
    "CACHE_SECONDS",
    "cached_genre_counts",
    "canonical_genre_map",
    "classification_document",
    "classify_document",
    "forget_spellings",
    "genre_policy",
    "genre_policy_for",
    "library_genre_counts",
    "review_written_genre",
]
