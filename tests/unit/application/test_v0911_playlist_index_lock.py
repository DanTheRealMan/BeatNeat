from pathlib import Path

from beatneat.application.playlist_index import _Store


def test_a_busy_index_keeps_the_note_for_a_different_reader(tmp_path: Path) -> None:
    path = tmp_path / "index.sqlite"
    writer = _Store(path)
    connection = writer._connected()
    try:
        connection.execute("BEGIN IMMEDIATE")
        writer.note_written("songs", "first")
    finally:
        connection.rollback()
        writer.close()

    reader = _Store(path)
    try:
        read = reader.written()
        assert read == {"songs": "first"}
        writer.note_written("songs", "second")
        reader.forget_written(read)
        assert reader.written() == {"songs": "second"}
        reader.forget_written(reader.written())
        assert reader.written() == {}
    finally:
        reader.close()
