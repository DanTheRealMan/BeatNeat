from __future__ import annotations

import io
import threading
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon
from sqlalchemy import update

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.ui import albums_controller as thumbnails
from beatneat.ui.library_workspace import INVENTORY_COVER_COLUMN
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_library_track_cover_is_cached_after_an_off_thread_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Synthetic.mp3"
    png = io.BytesIO()
    Image.new("RGB", (60, 60), "#51362c").save(png, "PNG")
    tags = ID3()
    tags.add(APIC(mime="image/png", type=3, desc="Synthetic", data=png.getvalue()))
    tags.save(source)
    stat = source.stat()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="ok",
        )
        session.execute(update(InventoryRecordModel).values(metadata_state="read", artwork_count=1))
    reads: list[threading.Thread] = []
    original = thumbnails.read_media_embedded_front_cover

    def read(path: str | Path) -> Any:
        reads.append(threading.current_thread())
        return original(path)

    monkeypatch.setattr(thumbnails, "read_media_embedded_front_cover", read)
    window = MainWindow(factory, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        # 0.9.10: in a narrow window the covers give way to Title, Artist and Album.
        window.resize(1900, 900)
        window.show()
        model = window.inventory_model

        def ready() -> bool:
            value = model.data(
                model.index(0, INVENTORY_COVER_COLUMN), Qt.ItemDataRole.DecorationRole
            )
            return isinstance(value, QIcon) and not value.isNull()

        qtbot.waitUntil(ready, timeout=2_000)
        assert ready()
        table = window.library_workspace.inventory_table
        table.clearSelection()
        assert not table.isColumnHidden(INVENTORY_COVER_COLUMN)
        cover_cell = table.visualRect(model.index(0, INVENTORY_COVER_COLUMN))
        rendered = table.viewport().grab().toImage().pixelColor(cover_cell.center())
        assert rendered == QColor("#51362c")
        assert len(reads) == 1
        assert reads[0] is not threading.main_thread()
        assert any(
            path.suffix in (".jpg", ".png")
            for path in (tmp_path / "cache" / "album-thumbnails").rglob("*")
        )
    finally:
        window.close()
