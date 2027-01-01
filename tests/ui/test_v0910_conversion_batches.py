"""A large conversion still needs a fresh preview and question for each part."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from beatneat.automation import format_conversion_operations as convert
from beatneat.config import UserSettings
from beatneat.db.models import Base, InventoryRecordModel, ScanRootModel
from beatneat.db.repositories import normalize_path


def test_planning_reports_the_library_walk_before_the_first_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    folder = str(tmp_path)
    with sessionmaker(engine).begin() as session:
        session.add(ScanRootModel(path=folder, normalized_path=normalize_path(folder)))
        for number in range(2100):
            path = str(tmp_path / f"Song {number}.mp3")
            session.add(
                InventoryRecordModel(
                    path=path,
                    normalized_path=normalize_path(path),
                    filename=f"Song {number}.mp3",
                    size_bytes=1,
                    modified_time_ns=1,
                    discovered_at=datetime(2026, 1, 1, tzinfo=UTC),
                    status="ok",
                )
            )
    service = Mock(session_factory=sessionmaker(engine))
    service._settings.return_value = UserSettings()
    operation = convert.FormatConversionOperations(service)
    monkeypatch.setattr(operation, "_roots", lambda _: (tmp_path,))
    request = convert.FormatConversionRequest(
        scope=convert.ConversionScope(library=True), location="beside", pilot_first=True
    )
    seen: list[tuple[int, int, str]] = []
    answer = operation.preview(
        request,
        progress=lambda done, total, name: seen.append((done, total, name)),
        is_cancelled=lambda: len(seen) >= 2,
    )
    assert answer["cancelled"] and answer["confirmation_id"] is None
    assert seen[1][1] == 2100
    assert 0 < seen[1][0] < 2100 and seen[1][2].endswith(".mp3")
    engine.dispose()
