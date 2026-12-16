"""Approved library copies of a file's song (0.7.90 part A, rules av and aw; 0.7.91, the library
fingerprint check and rule bi).

The rules:

* (av) "An audio-fingerprint match with an approved library copy is acceptable identity evidence":
  a file whose name and tags name different acts (ruling ab) is the act of the approved copy whose
  stored Chromaprint fingerprint matches the file's;
* (aw) a regional album title is retitled to its library twin's written title ("Breakdance" to
  "Breakin'") only when other evidence confirms the same song: the same MusicBrainz recording, or
  a matching acoustic fingerprint;
* (bi, second set) a track kept as a Various Artists original only because an approved copy sits
  under the same compilation is not enough: research decides and the copy is flagged for
  reopening.

0.7.91: reviewers used to compare every held row's fingerprint with the approved copies by hand
(the tool's own Chromaprint comparison, bit error rate under 0.15), and it settled several holds
a batch; Deep Research now does it for rows whose identity or version is
unresolved (``album_choice_library_fingerprint_holds``). The copies are found by any of several
titles (the tags', the file name's, research's), and the SQL no longer stops at 200 rows before
the titles are compared (0.7.90 read the first 200 applied proposals of the length window, so a
large library seldom reached the song).

An approved copy is another Library file whose metadata was decided: BeatNeat wrote its applied
proposal (``identification_candidates.status = 'applied'``: its artist, title, album, album
artist, date and MusicBrainz recording), or a reviewer kept its tags as "Verified correct as is"
(its own tags). Only copies whose length is within ``DURATION_WINDOW_SECONDS`` of the file's are
read, at most ``MAXIMUM_COPIES``; 0.7.92: files that are gone (status unavailable, missing or
error) are never copies, and a placeholder album or date on a copy is a missing value; fingerprints
are compared in memory (``domain/chromaprint``: a
bit error rate of at most 0.15 over at least 240 aligned items, about 30 seconds). Read-only.
"""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.credit_model import names_song
from beatneat.application.release_policy import VERIFIED_AS_IS_REASON
from beatneat.db.compressed_text import inventory_fingerprint_sql, inventory_has_fingerprint_sql
from beatneat.domain.chromaprint import (
    DEFAULT_ALIGNMENT_SECONDS,
    MIN_OVERLAP_ITEMS,
    FingerprintComparison,
    aligned_bit_error_rate,
    contained_bit_error_rate,
    decompress_fingerprint,
    window_compare,
)
from beatneat.domain.curation_rules_0792 import (
    without_placeholder_album,
    without_placeholder_date,
)

# 0.8.x (unreleased; part Z): a file's fingerprint, stored on its row or once in its
# fingerprint row.
_FINGERPRINT = inventory_fingerprint_sql("i")

DURATION_WINDOW_SECONDS: Final = 10.0
MAXIMUM_COPIES: Final = 200
# 0.7.91: the rows one title word may bring back before the titles are compared.
_MAXIMUM_ROWS: Final = 5000
_STOP_WORDS: Final = frozenset(
    {"the", "and", "you", "your", "for", "from", "with", "that", "this", "love", "song", "feat"}
)


@dataclass(frozen=True, slots=True)
class ApprovedCopy:
    """One approved copy of the file's song and whether its fingerprint matches the file's."""

    path: str
    artist: str
    title: str
    album: str | None
    recording_id: str | None
    release_group_id: str | None
    fingerprint_matches: bool
    # 0.7.91: the copy's written album artist and date (an applied proposal's, or a verified
    # copy's own tags); None when unknown.
    album_artist: str | None = None
    date: str | None = None
    track_total: int | None = None
    # 0.7.92 (ruling bu): the bit error rate of the copy's fingerprint against the file's (None
    # without both fingerprints or the overlap), the copy's length, and whether the copy is an
    # approved one (an applied proposal or "Verified correct as is") or another Library file read
    # with ``include_library``.
    bit_error_rate: float | None = None
    duration_seconds: float | None = None
    approved: bool = True
    # 0.7.92: the offset the comparison aligned the fingerprints at
    # (seconds; positive: the copy starts later) and the unaligned score, for the evidence.
    alignment_seconds: float | None = None
    raw_bit_error_rate: float | None = None
    # 0.7.94 (A2): the applied candidate's research summary (its markers: a Various Artists
    # original, a later hits compilation), release and position as written; a verified copy's or
    # Library file's own track and disc numbers (no summary, no release).
    summary: str | None = None
    release_id: str | None = None
    track_number: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None

    def fingerprint_note(self) -> str:
        """The comparison for an evidence text: "bit error 0.05 aligned at 3.2 s (unaligned
        0.24)"; empty without a comparison."""

        if self.bit_error_rate is None:
            return ""
        note = f"bit error {self.bit_error_rate:.2f}"
        if self.alignment_seconds:
            note += f" aligned at {self.alignment_seconds:+.1f} s"
        if self.raw_bit_error_rate is not None and self.raw_bit_error_rate != self.bit_error_rate:
            note += f" (unaligned {self.raw_bit_error_rate:.2f})"
        return note


# 0.7.94 (A9): comparisons cached per pair of stored fingerprints and alignment window (keyed by
# digests, so the cache holds no fingerprint text), at most this many.
_COMPARISON_CACHE_SIZE: Final = 4096
_COMPARISONS: OrderedDict[tuple[bytes, bytes, float, bool], FingerprintComparison | None] = (
    OrderedDict()
)
# 0.7.96 part B: a file shorter than this is matched by containment (its copies may
# run up to this long).
SHORT_CLIP_SECONDS: Final = 30.0
CONTAINMENT_COPY_MAX_SECONDS: Final = 1_200.0
_COMPARISONS_LOCK = threading.Lock()


def _digest(value: str) -> bytes:
    return hashlib.blake2b(value.encode("utf-8"), digest_size=16).digest()


def fingerprint_comparison(
    first: str | None,
    second: str | None,
    *,
    alignment_seconds: float = DEFAULT_ALIGNMENT_SECONDS,
    containment: bool = False,
) -> FingerprintComparison | None:
    """The comparison of two stored (compressed) Chromaprint fingerprints (0.7.92), or None
    without both, an algorithm mismatch or the overlap a comparison needs.

    0.7.94 (A9, ``fingerprint_alignment_max_seconds``): aligned up to ``alignment_seconds``
    either way by the coarse-to-fine search (``aligned_bit_error_rate``); the result is cached
    per pair and window.

    0.7.96 part B (``fingerprint_short_clip_containment``): with ``containment``, a
    fingerprint shorter than the 30 s a comparison needs is matched inside the other
    (``contained_bit_error_rate``)."""

    if not first or not second:
        return None
    key = (_digest(first), _digest(second), float(alignment_seconds), containment)
    with _COMPARISONS_LOCK:
        if key in _COMPARISONS:
            _COMPARISONS.move_to_end(key)
            return _COMPARISONS[key]
    left = decompress_fingerprint(first)
    right = decompress_fingerprint(second)
    result: FingerprintComparison | None
    if left is None or right is None or left.algorithm != right.algorithm:
        result = None
    elif containment and min(len(left.items), len(right.items)) < MIN_OVERLAP_ITEMS:
        result = contained_bit_error_rate(left.items, right.items)
    else:
        result = aligned_bit_error_rate(left.items, right.items, max_seconds=alignment_seconds)
    with _COMPARISONS_LOCK:
        _COMPARISONS[key] = result
        while len(_COMPARISONS) > _COMPARISON_CACHE_SIZE:
            _COMPARISONS.popitem(last=False)
    return result


def window_class(first: str | None, second: str | None) -> str | None:
    """0.7.97 part A: the windowed comparison's class of two stored
    (compressed) prints (``chromaprint.window_compare``), None without both or enough audio."""

    if not first or not second:
        return None
    left = decompress_fingerprint(first)
    right = decompress_fingerprint(second)
    if left is None or right is None or left.algorithm != right.algorithm:
        return None
    found = window_compare(left.items, right.items)
    return None if found is None else found.kind


def stored_fingerprint(session_factory: sessionmaker[Session], path: str) -> str | None:
    """0.7.97 part A: the stored fingerprint of one Library file, or None."""

    try:
        with session_factory() as session:
            value = session.execute(
                text(
                    f"SELECT {inventory_fingerprint_sql()} FROM inventory_records "  # nosec B608 # fixed column expression
                    "WHERE path = :path"
                ),
                {"path": path},
            ).scalar()
    except (SQLAlchemyError, OSError, ValueError):
        return None
    return None if value is None else str(value)


def clear_comparison_cache() -> None:
    """Forget every cached comparison (tests)."""

    with _COMPARISONS_LOCK:
        _COMPARISONS.clear()


def fingerprints_match(
    first: str | None,
    second: str | None,
    *,
    alignment_seconds: float = DEFAULT_ALIGNMENT_SECONDS,
    containment: bool = False,
) -> bool:
    """Two stored (compressed) Chromaprint fingerprints are one recording's audio."""

    comparison = fingerprint_comparison(
        first, second, alignment_seconds=alignment_seconds, containment=containment
    )
    return comparison is not None and comparison.matches()


def _title_word(title: str) -> str | None:
    """The longest word of a title (three letters or more, not a stop word), folded, for the
    SQL prefilter; None for a title without one."""

    folded = "".join(
        character if character.isalnum() else " "
        for character in unicodedata.normalize("NFKD", title.casefold())
        if not unicodedata.combining(character)
    )
    words = [word for word in folded.split() if len(word) >= 3 and word not in _STOP_WORDS]
    if not words:
        words = [word for word in folded.split() if len(word) >= 3]
    return max(words, key=len) if words else None


def approved_copies(
    session_factory: sessionmaker[Session],
    *,
    inventory_id: int,
    title: str | None,
    duration_seconds: float | None,
    fingerprint: str | None,
    titles: Iterable[str | None] = (),
    include_library: bool = False,
    alignment_seconds: float = DEFAULT_ALIGNMENT_SECONDS,
    containment: bool = False,
) -> tuple[ApprovedCopy, ...]:
    """The approved copies of the file's song (their title names ``title`` or one of ``titles``),
    each with whether its fingerprint matches ``fingerprint``; empty without a title or a
    length.

    0.7.92 (ruling bu): each copy carries its bit error rate against ``fingerprint`` and its
    length; ``include_library`` adds the Library's other fingerprinted files of the song that are
    not approved (``approved`` False: their tags, never decided), after the approved ones.

    0.7.94 (A9): fingerprints are aligned up to ``alignment_seconds`` either way
    (``fingerprint_alignment_max_seconds``)."""

    wanted = [
        " ".join(value.split()) for value in (title, *titles) if value and " ".join(value.split())
    ]
    if not wanted or duration_seconds is None:
        return ()
    # 0.7.94 (A9): a copy with a longer lead-in runs longer by as much, so with a fingerprint to
    # compare the length window widens to the alignment window.
    spread = max(DURATION_WINDOW_SECONDS, alignment_seconds if fingerprint else 0.0)
    window = {
        "id": inventory_id,
        "low": duration_seconds - spread,
        "high": duration_seconds + spread,
        "limit": _MAXIMUM_ROWS,
    }
    if containment and fingerprint and duration_seconds < SHORT_CLIP_SECONDS:
        # 0.7.96 part B: a short clip's copies are the longer tracks it lies in.
        window["low"] = duration_seconds * 0.8 - 1.0
        window["high"] = CONTAINMENT_COPY_MAX_SECONDS
    applied = text(
        f"SELECT i.path, {_FINGERPRINT}, c.artist, c.title, c.album, "  # nosec B608 # fixed column expression
        "c.provider_recording_id, "
        "c.release_group_id, c.album_artist, COALESCE(c.original_release_date, c.release_date), "
        "c.release_track_total, i.duration_seconds, 1, c.query_summary, c.provider_release_id, "
        "c.release_track_number, c.release_disc_number, c.release_disc_total "
        "FROM inventory_records i JOIN identification_candidates c "
        "ON c.inventory_record_id = i.id WHERE c.status = 'applied' AND i.id != :id "
        "AND i.status NOT IN ('unavailable', 'missing', 'error') "
        "AND i.duration_seconds BETWEEN :low AND :high AND lower(c.title) LIKE :word "
        "LIMIT :limit"
    )
    verified = text(
        f"SELECT DISTINCT i.path, {_FINGERPRINT}, i.artist, i.title, i.album, NULL, NULL, "  # nosec B608 # fixed column expression
        "i.album_artist, i.date, i.track_total, i.duration_seconds, 1, NULL, NULL, "
        "i.track_number, i.disc_number, i.disc_total "
        "FROM inventory_records i JOIN review_decisions d ON d.inventory_record_id = i.id "
        "WHERE d.decision = 'kept_unresolved' AND substr(d.reason, 1, :length) = :reason "
        "AND i.id != :id AND i.status NOT IN ('unavailable', 'missing', 'error') "
        "AND i.duration_seconds BETWEEN :low AND :high "
        "AND lower(i.title) LIKE :word LIMIT :limit"
    )
    library = text(
        f"SELECT i.path, {_FINGERPRINT}, i.artist, i.title, i.album, NULL, NULL, "  # nosec B608 # fixed column expression
        "i.album_artist, i.date, i.track_total, i.duration_seconds, 0, NULL, NULL, "
        "i.track_number, i.disc_number, i.disc_total "
        f"FROM inventory_records i WHERE i.id != :id AND {inventory_has_fingerprint_sql('i')} "
        "AND i.status NOT IN ('unavailable', 'missing', 'error') "
        "AND i.duration_seconds BETWEEN :low AND :high AND lower(i.title) LIKE :word "
        "AND NOT EXISTS (SELECT 1 FROM identification_candidates c "
        "WHERE c.inventory_record_id = i.id AND c.status = 'applied') LIMIT :limit"
    )
    words = sorted({word for value in wanted if (word := _title_word(value)) is not None})
    rows: list[Sequence[object]] = []
    with session_factory() as session:
        for word in words:
            pattern = f"%{word}%"
            rows.extend(session.execute(applied, {**window, "word": pattern}).all())
            rows.extend(
                session.execute(
                    verified,
                    {
                        **window,
                        "word": pattern,
                        "length": len(VERIFIED_AS_IS_REASON),
                        "reason": VERIFIED_AS_IS_REASON,
                    },
                ).all()
            )
        if include_library:
            for word in words:
                rows.extend(session.execute(library, {**window, "word": f"%{word}%"}).all())
    found: dict[tuple[str, str], ApprovedCopy] = {}
    for row in rows:
        path, stored, artist, copy_title, album, recording_id, group_id = row[:7]
        album_artist, date, track_total = row[7:10]
        copy_seconds = row[10] if len(row) > 10 else None
        approved = not (len(row) > 11 and row[11] == 0)
        summary, release_id, track_number, disc_number, disc_total = (
            tuple(row[12:17]) if len(row) >= 17 else (None, None, None, None, None)
        )
        if (
            not artist
            or not copy_title
            or not any(names_song(str(copy_title), value) for value in wanted)
        ):
            continue
        key = (str(path), str(artist))
        if key in found:
            continue
        comparison = fingerprint_comparison(
            None if stored is None else str(stored),
            fingerprint,
            alignment_seconds=alignment_seconds,
            containment=containment,
        )
        found[key] = ApprovedCopy(
            path=str(path),
            artist=" ".join(str(artist).split()),
            title=str(copy_title),
            # 0.7.92: a placeholder album ("[Standalone
            # Recordings]", empty) or date (1970-01-01; 0.7.93: never the year 1970 alone) is
            # missing, never agreement.
            album=without_placeholder_album(
                None if album is None else " ".join(str(album).split())
            ),
            recording_id=None if recording_id is None else str(recording_id),
            release_group_id=None if group_id is None else str(group_id),
            fingerprint_matches=comparison is not None and comparison.matches(),
            album_artist=None if album_artist is None else " ".join(str(album_artist).split()),
            date=without_placeholder_date(None if date is None else str(date)),
            track_total=int(track_total) if isinstance(track_total, int) else None,
            bit_error_rate=(
                None
                if comparison is None or comparison.overlap_items < comparison.min_overlap
                else comparison.bit_error_rate
            ),
            duration_seconds=(
                float(copy_seconds) if isinstance(copy_seconds, (int, float)) else None
            ),
            approved=approved,
            alignment_seconds=None if comparison is None else comparison.offset_seconds,
            raw_bit_error_rate=None if comparison is None else comparison.raw_bit_error_rate,
            summary=None if summary is None else str(summary),
            release_id=None if release_id is None else str(release_id),
            track_number=track_number if isinstance(track_number, int) else None,
            disc_number=disc_number if isinstance(disc_number, int) else None,
            disc_total=disc_total if isinstance(disc_total, int) else None,
        )
        if len(found) >= MAXIMUM_COPIES:
            break
    return tuple(found.values())


# 0.7.91 (ruling bi): album titles of Various Artists compilations, not soundtracks.
_SOUNDTRACK_TITLE: Final = re.compile(
    r"\b(soundtrack|motion picture|original score|o\.?s\.?t\.?|from the (?:film|movie)|"
    r"music from)\b",
    re.IGNORECASE,
)


def is_various_artists_compilation_copy(copy: ApprovedCopy) -> bool:
    """The copy sits on a Various Artists compilation that is no soundtrack (0.7.91, ruling bi:
    Devon'e "Energy" on 100% Pure Dance): its album artist is Various Artists and its album title
    names no film or soundtrack."""

    album_artist = (copy.album_artist or "").casefold().strip()
    if album_artist not in {"various artists", "various artist", "various"}:
        return False
    return not _SOUNDTRACK_TITLE.search(copy.album or "")


__all__ = [
    "DURATION_WINDOW_SECONDS",
    "MAXIMUM_COPIES",
    "ApprovedCopy",
    "approved_copies",
    "clear_comparison_cache",
    "fingerprint_comparison",
    "fingerprints_match",
    "is_various_artists_compilation_copy",
]
