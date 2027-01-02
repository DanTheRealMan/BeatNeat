"""Time a 300,000-song takeover with pytest -s tests/measure_moved_folder.py.

Clone one synthetic comparison. Measure the real database work, including backup,
but stand in for stat calls on files that exist only in the comparison.
"""

from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from tests.moved_folder_world import moved_folder_world

from beatneat.db.moved_folders import save_state


def test_large_takeover(tmp_path: Path) -> None:
    with moved_folder_world(tmp_path) as world:
        world.write("tone.flac")
        world.scan()
        world.remember("tone.flac")
        world.move()
        move = world.compare()
        with world.service.session_factory.begin() as session:
            db = session.connection()
            db.exec_driver_sql("""
                WITH RECURSIVE ids(n) AS (VALUES(2) UNION ALL SELECT n+1 FROM ids WHERE n<300000)
                INSERT INTO inventory_records
                (id,path,normalized_path,filename,size_bytes,modified_time_ns,status,discovered_at,artwork_count)
                SELECT n,replace(path,'tone.',printf('%06d.',n)),
                    replace(normalized_path,'tone.',printf('%06d.',n)),printf('%06d.flac',n),
                    size_bytes,modified_time_ns,status,discovered_at,0
                FROM inventory_records,ids WHERE id=1
            """)
            db.exec_driver_sql("""
                INSERT INTO music_folder_move_songs
                (move,inventory_record_id,old_path,old_key,old_size,old_time,
                new_path,new_key,new_size,new_time,sha256,outcome,proof)
                SELECT move,id,path,normalized_path,old_size,old_time,
                    replace(new_path,'tone.',printf('%06d.',id)),
                    replace(new_key,'tone.',printf('%06d.',id)),new_size,new_time,sha256,outcome,proof
                FROM inventory_records,music_folder_move_songs WHERE inventory_record_id=1 AND id>1
            """)
            move.document["counts"]["same"] = 300000
            save_state(session, move.id, "compared", move.document)
        service = world.takeover()
        with patch("beatneat.application.moved_folder_takeover._as_compared", lambda song: True):
            a = perf_counter()
            plan = service.preview(move.move_id)
            b = perf_counter()
            result = service.take_over(move.move_id, plan["confirmation_id"])
            c = perf_counter()
            assert result["taken"] == 300000
            undo = service.preview_undo(move.move_id)
            d = perf_counter()
            assert service.undo(move.move_id, undo["confirmation_id"])["state"] == "undone"
            e = perf_counter()
            print(
                f"timings in seconds: preview {b - a:.3f}, takeover {c - b:.3f}, "
                f"Undo preview {d - c:.3f}, Undo {e - d:.3f}"
            )
