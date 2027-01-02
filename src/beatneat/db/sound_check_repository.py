"""The songs of a sound check, kept by its run until the write takes them.

They lie beside the loudness readings of Audio leveling, which end with their run in the same
way. One song is one document, saved once and never changed: ``row`` for the person, ``work`` for
the write and ``reading`` for the next check.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from itertools import batched
from typing import Any, Final, NamedTuple

from sqlalchemy import bindparam, text

from beatneat.db.engine import SessionFactory
from beatneat.db.moved_places import earlier_files

_AT_ONCE: Final = 400


class CheckedSong(NamedTuple):
    """A song in the order of the check. ``place`` grows from song to song."""

    place: int
    key: str
    path: str
    status: str
    why: str


class SongWrite(NamedTuple):
    """The last step of the journal for a song that a write of this check took."""

    sequence: int
    path: str
    state: str
    entry: str


# Both the review counts and the overlap guard must see old and new plans.
# The unique preview nonce can precede the check ID. JSON key order is not identity.
SOUND_CHECK_PLAN: Final = (
    "json_extract(plan_document, '$.kind') = 'sound' AND "
    "json_extract(plan_document, '$.check_run_id') = :check_id"
)


class SoundCheckStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    def save(self, run_id: str, songs: Iterable[tuple[str, Mapping[str, Any]]]) -> None:
        """Save songs in this order. One that the run has already stays as it was."""

        values = [
            {"run": run_id, "key": key, "document": json.dumps(document, ensure_ascii=False)}
            for key, document in songs
        ]
        if not values:
            return
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_leveling_measurements "
                    "(run_id, source_path, measurement_document) VALUES (:run, :key, :document) "
                    "ON CONFLICT(run_id, source_path) DO NOTHING"
                ),
                values,
            )

    def songs(self, run_id: str, *, after: int = 0) -> list[CheckedSong]:
        """The songs that were checked since ``after``."""

        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT rowid, source_path, "
                    "json_extract(measurement_document, '$.row.path'), "
                    "json_extract(measurement_document, '$.row.status'), "
                    "json_extract(measurement_document, '$.why') "
                    "FROM audio_leveling_measurements "
                    "WHERE run_id = :run AND rowid > :after ORDER BY rowid"
                ),
                {"run": run_id, "after": after},
            ).all()
        return [
            CheckedSong(int(place), str(key), str(path), str(status), str(why or ""))
            for place, key, path, status, why in rows
        ]

    def parts(self, run_id: str, keys: Sequence[str], part: str) -> dict[str, Any]:
        """One part (``row``, ``work``, ``reading`` or ``claims``) of the documents of these
        songs. A song without it is left out."""

        found: dict[str, Any] = {}
        query = text(
            "SELECT source_path, json_extract(measurement_document, :part) "
            "FROM audio_leveling_measurements WHERE run_id = :run AND source_path IN :keys"
        ).bindparams(bindparam("keys", expanding=True))
        with self._sessions() as session:
            for some in batched(keys, _AT_ONCE):
                # Only readings can be reused. A row, work or claim still names the exact
                # paths the person saw when the check ran.
                old = earlier_files(session, list(some)) if part == "reading" else []
                wanted = set(some).union(row.key for row in old)
                rows = session.execute(
                    query, {"part": f"$.{part}", "run": run_id, "keys": list(wanted)}
                )
                saved = {str(key): json.loads(value) for key, value in rows if value}
                found.update((key, saved[key]) for key in some if key in saved)
                for row in old:
                    reading = saved.get(row.key)
                    if (
                        isinstance(reading, dict)
                        and reading.get("size_bytes") == row.size
                        and reading.get("modified_time_ns") == row.modified
                        and reading.get("sha256") == row.digest
                    ):
                        found.setdefault(
                            row.current_key, {**reading, "modified_time_ns": row.current_time}
                        )
        return found

    def writer(self, confirmation: str) -> str | None:
        """The run that took this confirmation of a sound write."""

        with self._sessions() as session:
            found = session.execute(
                text(
                    "SELECT claimed_run FROM format_conversion_plans WHERE confirmation_id = :id "
                    "AND json_extract(plan_document, '$.kind') = 'sound'"
                ),
                {"id": confirmation},
            ).scalar_one_or_none()
        return None if found is None else str(found)

    def writes(self, run_id: str, *, after: int = 0) -> list[SongWrite]:
        """What writes did with songs of this check since step ``after`` of the journal."""

        with self._sessions() as session:
            runs = list(
                session.scalars(
                    text(
                        "SELECT claimed_run FROM format_conversion_plans "  # nosec B608: constant predicate
                        "WHERE claimed_run IS NOT NULL "
                        f"AND {SOUND_CHECK_PLAN}"
                    ),
                    {"check_id": run_id},
                )
            )
            if not runs:
                return []
            query = text(
                "SELECT sequence, source_path, event_type, conversion_id "
                "FROM format_conversion_events "
                "WHERE sequence > :after AND run_id IN :runs ORDER BY sequence"
            ).bindparams(bindparam("runs", expanding=True))
            found = session.execute(query, {"after": after, "runs": runs}).all()
        return [SongWrite(int(row[0]), str(row[1]), str(row[2]), str(row[3])) for row in found]

    def copy(self, run_id: str, to_run: str, keys: Sequence[str]) -> None:
        """Give a write its own songs, so that it can go on when the check is gone."""

        query = text(
            "INSERT INTO audio_leveling_measurements "
            "(run_id, source_path, measurement_document) "
            "SELECT :to, source_path, json_object("
            "'row', json_extract(measurement_document, '$.row'), "
            "'work', json_extract(measurement_document, '$.work')) "
            "FROM audio_leveling_measurements "
            "WHERE run_id = :run AND source_path IN :keys "
            "ON CONFLICT(run_id, source_path) DO NOTHING"
        ).bindparams(bindparam("keys", expanding=True))
        with self._sessions.begin() as session:
            for some in batched(keys, _AT_ONCE):
                session.execute(query, {"to": to_run, "run": run_id, "keys": list(some)})


__all__ = ["CheckedSong", "SongWrite", "SoundCheckStore"]
