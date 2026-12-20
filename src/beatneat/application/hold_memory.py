"""The hold memory: a new copy of a recording another copy's reviewer hold already holds
(0.7.96, part C: A3).

In a measured review about a fifth of the holds repeated an earlier batch's hold of the same
song ("as held before"): the song was researched and reviewed again from scratch. The repeats
are different copies, so the memory is keyed by the recording, not the path:

1. the same stored fingerprint (identical audio);
2. a strong AcoustID recording (score 0.9 or more) both copies' fingerprints matched;
3. the same song (title and act, folded) whose fingerprints match after alignment
   (``library_copies.fingerprints_match``).

Every active reviewer hold counts (a group's, a follow-up's: the contradictions audit's 100 holds
included); a hold superseded, revoked or stale (its audio changed) does not. ``known_hold`` names
the hold a copy repeats, with the group (the tranche job that recorded it, else its label) and
the reason (the hold's note); ``new_evidence`` says why research should look again anyway: the
research resolver changed since the hold (a new release of the rules), or the copy's fingerprint
names a strong AcoustID recording the held copy's does not.

Read-only.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application.library_copies import fingerprints_match, window_class
from beatneat.db.compressed_text import inventory_fingerprint_sql, sql_text

STRONG_RECORDING_SCORE: Final = 0.9
_CHUNK: Final = 500


def song_key(title: object, artist: object) -> tuple[str, str]:
    def folded(value: object) -> str:
        text_value = unicodedata.normalize("NFKD", str(value or "")).casefold()
        text_value = "".join(
            character for character in text_value if not unicodedata.combining(character)
        )
        return re.sub(r"[^a-z0-9]+", "", text_value.replace("&", " and "))

    title_text = str(title or "").split("(")[0].split("[")[0]
    artist_text = str(artist or "")
    for separator in (" feat.", " feat ", " featuring ", " ft. ", " with ", " & ", " and "):
        index = artist_text.casefold().find(separator)
        if index > 0:
            artist_text = artist_text[:index]
            break
    return folded(title_text), folded(artist_text)


@dataclass(frozen=True, slots=True)
class KnownHold:
    """One active reviewer hold and what identifies its recording."""

    decision_id: str
    inventory_record_id: int
    path: str
    reason: str
    decided_at: str
    song: tuple[str, str]
    fingerprint: str | None
    group: str | None = None
    resolver_version: str | None = None
    recordings: frozenset[str] = field(default_factory=frozenset)

    def message(self) -> str:
        return f"held for {self.group or 'an earlier review'}: {self.reason}"

    def document(self, *, matched_by: str) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "path": self.path,
            "group": self.group,
            "reason": self.reason,
            "decided_at": self.decided_at,
            "resolver_version": self.resolver_version,
            "matched_by": matched_by,
            "message": self.message(),
        }


@dataclass(frozen=True, slots=True)
class Copy:
    """A copy about to be researched."""

    inventory_record_id: int
    title: str | None
    artist: str | None
    fingerprint: str | None
    recordings: frozenset[str]


class HoldMemory:
    """The active holds, indexed by fingerprint, AcoustID recording and song."""

    def __init__(self, holds: Iterable[KnownHold], *, window_compare: bool = False) -> None:
        self.holds = tuple(holds)
        # 0.7.97 part A: a song's copies whose prints the aligned bit error
        # does not match are one recording when every 15-second window matches at one shift.
        self.window_compare = window_compare
        self._by_fingerprint: dict[str, list[KnownHold]] = {}
        self._by_recording: dict[str, list[KnownHold]] = {}
        self._by_song: dict[tuple[str, str], list[KnownHold]] = {}
        for hold in self.holds:
            if hold.fingerprint:
                self._by_fingerprint.setdefault(hold.fingerprint, []).append(hold)
            for recording in hold.recordings:
                self._by_recording.setdefault(recording, []).append(hold)
            if hold.song[0] and hold.song[1]:
                self._by_song.setdefault(hold.song, []).append(hold)

    def known_hold(self, copy: Copy) -> tuple[KnownHold, str] | None:
        """The hold of another copy of ``copy``'s recording, and how it matched."""

        def other(holds: Sequence[KnownHold]) -> list[KnownHold]:
            return [hold for hold in holds if hold.inventory_record_id != copy.inventory_record_id]

        if copy.fingerprint:
            found = other(self._by_fingerprint.get(copy.fingerprint, ()))
            if found:
                return _latest(found), "fingerprint"
        for recording in sorted(copy.recordings):
            found = other(self._by_recording.get(recording, ()))
            if found:
                return _latest(found), "acoustid_recording"
        song = song_key(copy.title, copy.artist)
        if copy.fingerprint and song[0] and song[1]:
            found = [
                hold
                for hold in other(self._by_song.get(song, ()))
                if hold.fingerprint and fingerprints_match(copy.fingerprint, hold.fingerprint)
            ]
            if found:
                return _latest(found), "aligned_fingerprint"
            if self.window_compare:
                windowed = [
                    hold
                    for hold in other(self._by_song.get(song, ()))
                    if hold.fingerprint
                    and window_class(copy.fingerprint, hold.fingerprint) == "same_recording"
                ]
                if windowed:
                    return _latest(windowed), "window_fingerprint"
        return None


def _latest(holds: Sequence[KnownHold]) -> KnownHold:
    return max(holds, key=lambda hold: hold.decided_at)


def new_evidence(hold: KnownHold, copy: Copy, *, resolver_version: str) -> str | None:
    """Why research should look at ``copy`` again although ``hold`` holds its recording."""

    if hold.resolver_version != resolver_version:
        return (
            f"the research resolver changed since the hold ({hold.resolver_version or 'unknown'}"
            f" -> {resolver_version})"
        )
    new = sorted(copy.recordings - hold.recordings)
    if new:
        return (
            "the copy's fingerprint names AcoustID recording(s) the held copy's does not "
            f"({new[0]})"
        )
    return None


def load(session: Session) -> HoldMemory:
    """Every active reviewer hold with its recording's identity, group and resolver."""

    rows = session.execute(
        text(
            "SELECT d.id, d.inventory_record_id, d.note, d.path, d.decided_at, i.title, i.artist, "
            f"{inventory_fingerprint_sql('i')}, i.current_fingerprint_id "  # nosec B608 # fixed column expression
            "FROM reviewer_decisions d "
            "JOIN inventory_records i ON i.id = d.inventory_record_id "
            "WHERE d.kind = 'hold' AND NOT EXISTS (SELECT 1 FROM reviewer_decision_events e "
            "WHERE e.decision_id = d.id AND e.event IN ('superseded', 'revoked', 'stale'))"
        )
    ).all()
    if not rows:
        return HoldMemory(())
    ids = sorted({int(row[1]) for row in rows})
    groups = _groups(session, ids)
    runs = _runs(session, ids)
    leads = recording_leads(session, ids)
    holds: list[KnownHold] = []
    for decision_id, record_id, note, path, decided_at, title, artist, fingerprint, _fp in rows:
        decided = str(decided_at)
        holds.append(
            KnownHold(
                decision_id=str(decision_id),
                inventory_record_id=int(record_id),
                path=str(path),
                reason=" ".join(str(note or "").split())[:500],
                decided_at=decided,
                song=song_key(title, artist),
                fingerprint=None if fingerprint is None else str(fingerprint),
                group=groups.get(int(record_id)),
                resolver_version=_resolver_at(runs.get(int(record_id), ()), decided),
                recordings=leads.get(int(record_id), frozenset()),
            )
        )
    return HoldMemory(holds)


def _groups(session: Session, ids: Sequence[int]) -> dict[int, str]:
    """The tranche job (its name, else its label) that recorded each track's latest hold."""

    found: dict[int, tuple[str, str]] = {}
    for start in range(0, len(ids), _CHUNK):
        rows = session.execute(
            text(
                "SELECT i.inventory_record_id, j.name, i.decision_document, i.updated_at "
                "FROM tranche_job_items i JOIN tranche_jobs j ON j.tranche_id = i.tranche_id "
                "WHERE i.decision = 'hold' AND i.inventory_record_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(ids[start : start + _CHUNK])},
        ).all()
        for record_id, name, document, updated_at in rows:
            label: str | None = None
            try:
                label = json.loads(str(document)).get("label")
            except (TypeError, ValueError, AttributeError):
                label = None
            group = str(name or label or "")
            if not group:
                continue
            current = found.get(int(record_id))
            if current is None or str(updated_at) >= current[1]:
                found[int(record_id)] = (group, str(updated_at))
    return {record_id: group for record_id, (group, _at) in found.items()}


def _runs(session: Session, ids: Sequence[int]) -> dict[int, list[tuple[str, str]]]:
    runs: dict[int, list[tuple[str, str]]] = {}
    for start in range(0, len(ids), _CHUNK):
        rows = session.execute(
            text(
                "SELECT inventory_record_id, created_at, resolver_version FROM identification_runs "
                "WHERE inventory_record_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(ids[start : start + _CHUNK])},
        ).all()
        for record_id, created_at, resolver in rows:
            runs.setdefault(int(record_id), []).append((str(created_at), str(resolver)))
    return runs


def _resolver_at(runs: Sequence[tuple[str, str]], decided_at: str) -> str | None:
    """The resolver of the held copy's newest research run made before the hold."""

    before = [run for run in runs if _sortable(run[0]) <= _sortable(decided_at)]
    return max(before, key=lambda run: _sortable(run[0]))[1] if before else None


def _sortable(value: str) -> str:
    """Timestamps of SQLite (``2026-11-01 17:00:39.627038``) and ISO 8601 compared alike."""

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None).isoformat()
    except ValueError:
        return value


def recording_leads(session: Session, ids: Sequence[int]) -> dict[int, frozenset[str]]:
    """The strong AcoustID recordings each track's current fingerprint matched."""

    found: dict[int, set[str]] = {}
    for start in range(0, len(ids), _CHUNK):
        rows = session.execute(
            text(
                f"SELECT r.inventory_record_id, {sql_text('p.payload')} FROM provider_results p "  # nosec B608 # fixed column expression
                "JOIN identification_runs r ON r.id = p.identification_run_id "
                "JOIN inventory_records i ON i.id = r.inventory_record_id "
                "AND i.current_fingerprint_id = r.fingerprint_id "
                "WHERE p.provider = 'acoustid' AND p.result_kind = 'fingerprint_match' "
                "AND r.inventory_record_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(ids[start : start + _CHUNK])},
        ).all()
        for record_id, payload in rows:
            try:
                document = json.loads(str(payload))
                score = float(document.get("score") or 0.0)
                recordings = document.get("recording_ids") or ()
            except (TypeError, ValueError, AttributeError):
                continue
            if score < STRONG_RECORDING_SCORE:
                continue
            found.setdefault(int(record_id), set()).update(
                str(recording) for recording in recordings if isinstance(recording, str)
            )
    return {record_id: frozenset(values) for record_id, values in found.items()}


def copies(session: Session, records: Sequence[Any]) -> dict[int, Copy]:
    """The copies about to be researched (inventory records), with their strong recordings."""

    ids = sorted({int(record.id) for record in records})
    leads = recording_leads(session, ids)
    rows: Mapping[int, Any] = {
        int(row[0]): row
        for start in range(0, len(ids), _CHUNK)
        for row in session.execute(
            text(
                f"SELECT id, title, artist, {inventory_fingerprint_sql()} FROM inventory_records "  # nosec B608 # fixed column expression
                "WHERE id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": ids[start : start + _CHUNK]},
        ).all()
    }
    return {
        record_id: Copy(
            inventory_record_id=record_id,
            title=row[1],
            artist=row[2],
            fingerprint=None if row[3] is None else str(row[3]),
            recordings=leads.get(record_id, frozenset()),
        )
        for record_id, row in rows.items()
    }
