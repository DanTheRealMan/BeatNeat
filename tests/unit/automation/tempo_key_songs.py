"""Test helper: songs with saved BPM and key readings, as a finished measurement leaves them.

The files are real synthetic MP3s that the Library has scanned, so previews, writes and Undo run
for real. Only the listening is left out: a test says what was heard.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TBPM, TKEY
from sqlalchemy import select, text

from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.application.source_revision import source_revision
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path

_PCM = ("a" * 64, "b" * 64, "c" * 64)


class TempoSongs:
    """One measurement of a folder of songs."""

    run_id = "c" * 32

    def __init__(self, service: AutomationService, source: Path) -> None:
        self.service = service
        self.source = source
        self.folder = source.parent / "Tempo songs"
        self.folder.mkdir()
        self.heard: list[tuple[Path, dict[str, Any]]] = []
        self._rows: list[dict[str, Any]] = []
        self._begun = False

    def song(
        self,
        name: str,
        *,
        bpm: float | None = None,
        key: str | None = None,
        votes: tuple[int, int] = (3, 3),
        tags: tuple[str, str] = ("", ""),
        status: str = "measured",
        **more: Any,
    ) -> Path:
        """``votes`` are the places that agreed on the tempo and on the key, ``tags`` the BPM and
        key tags of the file; ``more`` goes into the saved reading as it is."""

        path = self.folder / name
        shutil.copyfile(self.source, path)
        written = ID3(path)
        for name_, frame, value in (("TBPM", TBPM, tags[0]), ("TKEY", TKEY, tags[1])):
            written.delall(name_)
            if value:
                written.add(frame(encoding=3, text=[value]))
        written.save(path)
        reading = {
            "status": status,
            "bpm": bpm,
            "initial_key": key,
            "analysed_seconds": 45.0,
            "windows_read": 3,
            "bpm_agreements": votes[0] if bpm is not None else 0,
            "key_agreements": votes[1] if key is not None else 0,
            "bpm_confidence": "lower" if votes[0] == 1 else "supported",
            "decoder_windows": [{"start_seconds": place} for place in (0.0, 72.0, 144.0)],
            "tag_comparison": {
                "current": {name: list(values) for name, values in read_musical_tags(path).items()},
                "proposed": {},
            },
            **more,
        }
        self.heard.append((path, reading))
        return path

    @property
    def paths(self) -> list[str]:
        return [str(path) for path, _reading in self.heard]

    def begin(self, arguments: dict[str, Any] | None = None) -> None:
        """Scan the songs into the Library and start the measurement."""

        self.service.scan(roots=[self.folder])
        with self.service.session_factory.begin() as session:
            known = {
                row.normalized_path: row for row in session.scalars(select(InventoryRecordModel))
            }
            for place, (path, reading) in enumerate(self.heard, start=1):
                row = known[normalize_path(path)]
                comparison = reading["tag_comparison"]
                if reading["status"] in {"measured", "insufficient_signal"}:
                    proof = MeasurementRevision(source_revision(path), _PCM)
                    comparison.setdefault("measurement_revision", proof.document())
                self._rows.append(
                    {
                        "run": self.run_id,
                        "place": place,
                        "song": row.id,
                        "key": row.normalized_path,
                        "path": row.path,
                        "size": row.size_bytes,
                        "time": row.modified_time_ns,
                        "outcome": reading["status"],
                        "document": json.dumps({"path": row.path, **reading}),
                    }
                )
            session.execute(
                text(
                    "INSERT INTO operation_runs (run_id, operation, status, transport, "
                    "arguments_document, progress_document, segments_document, segment, "
                    "item_count, submitted_at, started_at, updated_at) VALUES (:run, "
                    "'library.tempo_key.batch.measure', 'running', 'test', :arguments, '{}', "
                    "'[]', 1, 0, :at, :at, :at)"
                ),
                {
                    "run": self.run_id,
                    "arguments": json.dumps(arguments or {}),
                    "at": "2026-01-01T00:00:00+00:00",
                },
            )
            session.execute(
                text(
                    "INSERT INTO tempo_key_batches (run_id, scope_count, candidate_count) "
                    "VALUES (:run, :count, :count)"
                ),
                {"run": self.run_id, "count": len(self._rows)},
            )
            session.execute(
                text(
                    "INSERT INTO tempo_key_batch_tracks (run_id, ordinal, inventory_id, "
                    "normalized_path, path, size_bytes, modified_time_ns) VALUES "
                    "(:run, :place, :song, :key, :path, :size, :time)"
                ),
                self._rows,
            )
        self._begun = True

    def hear(self, first: int, last: int) -> None:
        """The measurement has read the songs from ``first`` to ``last``."""

        with self.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE tempo_key_batch_tracks SET outcome = :outcome, "
                    "measurement_document = :document, has_suggestion = 0 "
                    "WHERE run_id = :run AND ordinal = :place"
                ),
                self._rows[first:last],
            )

    def finish(self) -> None:
        if not self._begun:
            self.begin()
        self.hear(0, len(self._rows))
        with self.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE operation_runs SET status = 'completed', result_document = '{}', "
                    "finished_at = :at WHERE run_id = :run"
                ),
                {"run": self.run_id, "at": "2026-01-01T00:01:00+00:00"},
            )


__all__ = ["TempoSongs"]
