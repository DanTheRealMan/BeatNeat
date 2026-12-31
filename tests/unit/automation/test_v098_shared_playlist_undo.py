"""0.9.8: albums that share a playlist, undone in any order or after another Rename.

Synthetic songs only: UTF-16, ANSI and UTF-8 playlists with every line ending.
"""

from __future__ import annotations

import re
from codecs import BOM_UTF8, BOM_UTF16_LE
from pathlib import Path
from uuid import uuid4

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application.filename_rename import FilenameRenameError

_RECORD = re.compile(r"([^\r\n]*)(\r\n|\r|\n|$)")


def _records(text: str) -> list[tuple[str, str]]:
    return [(line, end) for line, end in _RECORD.findall(text) if line or end]


def _song(line: str) -> bool:
    return bool(line) and not line.startswith("#")


def _resolve(playlist: Path, line: str) -> Path:
    path = Path(line.replace("\\", "/"))
    return (path if path.is_absolute() else playlist.parent / path).resolve()


def _albums(service, preview_id: str) -> list[list[dict]]:
    rows = service.invoke(ITEMS, {"preview_id": preview_id, "kind": "move"})["items"]
    found: dict[int, list[dict]] = {}
    for row in rows:
        found.setdefault(int(str(row["album_key"]).rsplit("/", 1)[1]), []).append(row)
    return [found[key] for key in sorted(found)]


class Playlist:
    def __init__(self, path: Path, bom: bytes, encoding: str, ending: str, lines: list[str]):
        self.path, self.bom, self.encoding = path, bom, encoding
        path.write_bytes(bom + "".join(line + ending for line in lines).encode(encoding))
        self.original = path.read_bytes()

    def text(self, data: bytes) -> list[tuple[str, str]]:
        assert data.startswith(self.bom)
        return _records(data[len(self.bom) :].decode(self.encoding))

    def mix(self, full: bytes, undone_lines: set[int]) -> bytes:
        """``full`` with the given (0-based) records taken from the original."""
        old, new = self.text(self.original), self.text(full)
        out = [old[i] if i in undone_lines else new[i] for i in range(len(new))]
        return self.bom + "".join(a + b for a, b in out).encode(self.encoding)


def _build(library, *, suffix: str, bom: bytes, encoding: str, ending: str):
    a = library.album("Rip/Ä", 2, album="Wood")
    b = library.album("Rip/B", 1, album="Pier")
    c = library.album("Rip/C", 1, album="Été")
    calm = library.song("The Alders/Fair/01 - Calm.mp3", title="Calm", album="Fair")
    lists = library.root / "Lists"
    lists.mkdir()
    back = "..\\" + library.below(c[0]).replace("/", "\\")
    lines = [
        "#EXTM3U",
        "#EXTINF:12,The Alders - Ça va",
        f"../{library.below(a[0])}",
        str(b[0]),
        "#EXTINF:5,Été",
        back,
        f"../{library.below(calm)}",
        str(a[1]).replace("\\", "/"),
        "",
        f"../{library.below(a[0])}",
        "# trailing comment",
    ]
    playlist = Playlist(lists / f"Mix{suffix}", bom, encoding, ending, lines)
    return playlist, [*a, *b, *c], calm


def _check_full(playlist: Playlist, full: bytes, moves: dict[Path, Path]) -> dict[int, Path]:
    """Every moved line names its target in its own style; every other record is unchanged.
    Returns the record index -> moved source."""
    owners: dict[int, Path] = {}
    old, new = playlist.text(playlist.original), playlist.text(full)
    assert len(old) == len(new)
    for index, ((was, was_end), (now, now_end)) in enumerate(zip(old, new, strict=True)):
        assert was_end == now_end
        source = _resolve(playlist.path, was) if _song(was) else None
        if source in moves:
            owners[index] = source
            assert _resolve(playlist.path, now) == moves[source].resolve(), (was, now)
            assert (
                Path(was.replace("\\", "/")).is_absolute()
                == Path(now.replace("\\", "/")).is_absolute()
            )
            assert ("\\" in was) == ("\\" in now) and ("/" in was) == ("/" in now), (was, now)
        else:
            assert was == now
    return owners


CASES = {
    "utf16-lf": (".m3u", BOM_UTF16_LE, "utf-16-le", "\n"),
    "ansi-crlf": (".m3u", b"", "cp1252", "\r\n"),
    "utf8bom-cr": (".m3u8", BOM_UTF8, "utf-8", "\r"),
}


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("order", [(1, 2, 0), (0, 1, 2), (2, 1, 0)])
def test_three_albums_share_one_playlist_any_undo_order(tmp_path: Path, case: str, order) -> None:
    suffix, bom, encoding, ending = CASES[case]
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        playlist, songs, _ = _build(
            library, suffix=suffix, bom=bom, encoding=encoding, ending=ending
        )
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["move"] == 3 and plan["albums"]["held"] == 0, plan
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 0, run
        groups = _albums(service, plan["preview_id"])
        moves = {Path(r["source"]).resolve(): Path(r["target"]) for g in groups for r in g}
        assert len(moves) == 4
        full = playlist.path.read_bytes()
        owners = _check_full(playlist, full, moves)
        assert len(owners) == 5  # a[0] twice, b, c, a[1]
        undone: set[int] = set()
        for step in order:
            group = groups[step]
            service.undo_filename_rename(str(group[0]["operation_id"]))
            sources = {Path(r["source"]).resolve() for r in group}
            undone |= {index for index, source in owners.items() if source in sources}
            assert playlist.path.read_bytes() == playlist.mix(full, undone), (case, order, step)
            assert all(Path(r["source"]).exists() for r in group)
        assert playlist.path.read_bytes() == playlist.original
        assert all(song.exists() for song in songs)
        assert not service.recovery_attention()["items"]


@pytest.mark.parametrize("line", ["song", "comment", "other album"])
def test_the_undo_keeps_an_outside_edit_of_the_playlist(tmp_path: Path, line: str) -> None:
    """0.9.10: each album puts back its own lines, whatever else something changed there."""
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        playlist, _, calm = _build(
            library, suffix=".m3u8", bom=BOM_UTF8, encoding="utf-8", ending="\r\n"
        )
        service = library.service
        plan = _preview(service)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["failed_albums"] == 0, run
        groups = _albums(service, plan["preview_id"])
        data = playlist.path.read_bytes()
        records = playlist.text(data)
        if line == "other album":
            # Another album of the same Rename: neither its old nor its new text.
            target = Path(groups[-1][0]["target"]).resolve()
            index = next(
                i
                for i, (text, _) in enumerate(records)
                if _song(text) and _resolve(playlist.path, text) == target
            )
            records[index] = ("../Elsewhere/someone else.mp3", records[index][1])
        else:
            old, new = (
                (f"../{library.below(calm)}", "../Elsewhere/someone else.mp3")
                if line == "song"
                else ("# trailing comment", "# another comment")
            )
            records = [(new if text == old else text, end) for text, end in records]
        edited = playlist.bom + "".join(a + b for a, b in records).encode(playlist.encoding)
        assert edited != data
        playlist.path.write_bytes(edited)
        for group in reversed(groups):
            undone = service.undo_filename_rename(str(group[0]["operation_id"]))
            if line != "other album" or group is not groups[-1]:
                (left,) = undone["playlists_left"]
                assert (left["path"], left["code"]) == (str(playlist.path), "playlist_own_lines")
            assert all(Path(row["source"]).exists() for row in group)
        theirs = playlist.text(edited)
        expected = [
            mine if ours == theirs[index] else theirs[index]
            for index, (mine, ours) in enumerate(
                zip(playlist.text(playlist.original), playlist.text(data), strict=True)
            )
        ]
        assert playlist.text(playlist.path.read_bytes()) == expected
        assert not service.recovery_attention()["items"]


def _undo(service, operation: str) -> str:
    try:
        service.undo_filename_rename(operation)
    except FilenameRenameError:
        return "refused"
    return "done"


@pytest.mark.parametrize("latest_first", [False, True])
def test_a_later_selected_rename_of_the_same_playlist(tmp_path: Path, latest_first: bool) -> None:
    """An album's Undo never takes over another Rename's line. 0.9.10: so the order is free."""
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        (a,) = library.album("Rip/A", 1, album="Wood")
        (b,) = library.album("Rip/B", 1, album="Pier")
        lists = library.root / "Lists"
        lists.mkdir()
        playlist = lists / "Mix.m3u8"
        lines = [f"../{library.below(a)}", f"../{library.below(b)}", "../Loose/x.mp3"]
        playlist.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        original = playlist.read_bytes()
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["move"] == 2, plan
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["failed_albums"] == 0, run
        first, second = (str(g[0]["operation_id"]) for g in _albums(service, plan["preview_id"]))
        after_run = playlist.read_bytes()
        # Later and separately, a selected-songs Rename moves another song the playlist names.
        x = library.song("Loose/x.mp3", title="Ex", album="Solo")
        selected = str(library.rename([x])["operation_id"])
        assert playlist.read_bytes() != after_run
        if latest_first:
            assert [_undo(service, op) for op in (selected, second, first)] == ["done"] * 3
        else:
            assert _undo(service, first) == "done"
            # The selected Rename's line stays, so its Undo still works, and then every other.
            assert library.below(x).encode() not in playlist.read_bytes()
            assert [_undo(service, op) for op in (selected, second)] == ["done"] * 2
        assert playlist.read_bytes() == original
        assert x.exists() and a.exists() and b.exists()
        assert not service.recovery_attention()["items"]


@pytest.mark.parametrize("between", ["undo_first", "edit_own_line", "edit_other_line", "none"])
def test_stop_between_albums_then_resume(tmp_path: Path, between: str) -> None:
    from beatneat.automation.whole_rename import WholeRename
    from beatneat.db.operation_run_repository import OperationRunRepository
    from beatneat.domain.rename_batch_requests import RenameBatchExecuteRequest

    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        playlist, _, calm = _build(
            library, suffix=".m3u", bom=BOM_UTF16_LE, encoding="utf-16-le", ending="\r\n"
        )
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["move"] == 3
        arguments = {"confirmation_id": plan["confirmation_id"], "keep_copies": False}
        previous_id = uuid4().hex
        with service.engine.begin() as db:
            OperationRunRepository(db).insert(
                run_id=previous_id,
                operation=EXECUTE,
                lane="write",
                status="running",
                transport="http",
                arguments=arguments,
                items=(),
                owner="other-host:4242:test",
                owner_process_id=4242,
                progress={"done": 0, "total": 3},
            )

        class Interrupted:
            run_id = previous_id
            segment = 1
            resumed_from = None

            def should_stop(self):
                with service.engine.connect() as db:
                    return (
                        db.exec_driver_sql("SELECT count(*) FROM rename_batch_receipts").scalar()
                        > 0
                    )

            def position_progress(self, *args, **kwargs):
                pass

        first = WholeRename(service).execute(RenameBatchExecuteRequest(**arguments), Interrupted())
        assert first["completed_albums"] == 1, first
        groups = _albums(service, plan["preview_id"])
        done = [g for g in groups if g[0].get("operation_id")]
        assert len(done) == 1
        after_first = playlist.path.read_bytes()
        assert after_first != playlist.original
        records = playlist.text(after_first)
        if between == "undo_first":
            service.undo_filename_rename(str(done[0][0]["operation_id"]))
            assert playlist.path.read_bytes() == playlist.original
        elif between in ("edit_own_line", "edit_other_line"):
            moved = {Path(r["target"]).resolve() for r in done[0]}
            calm_key = calm.resolve()
            for index, (line, end) in enumerate(records):
                if not _song(line):
                    continue
                target = _resolve(playlist.path, line)
                if (between == "edit_own_line" and target in moved) or (
                    between == "edit_other_line" and target == calm_key
                ):
                    records[index] = ("../Elsewhere/x.mp3", end)
                    break
            else:
                raise AssertionError("no line to edit")
            playlist.path.write_bytes(
                playlist.bom + "".join(a + b for a, b in records).encode(playlist.encoding)
            )
        before_resume = playlist.path.read_bytes()
        assert service.operation_runs.recover_interrupted() == [previous_id]
        continued = service.resume_operation_run(previous_id)
        final = service.get_operation_run(continued["run_id"], wait_seconds=120)
        assert final["status"] == "completed", final
        result = final["result"]
        rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
        held = [r for r in rows if r.get("route") == "held"]
        if between in ("edit_own_line", "edit_other_line"):
            # Albums 2 and 3 must be held (the playlist changed outside), the file untouched.
            assert result["failed_albums"] == 2, result
            assert playlist.path.read_bytes() == before_resume
            assert held and all("Mix.m3u" in str(r["reason"]) for r in held), held
        else:
            if between == "none":
                assert result["failed_albums"] == 0, result
            assert result["completed_albums"] >= 2, result
            groups = _albums(service, plan["preview_id"])
            undone_op = done[0][0]["operation_id"] if between == "undo_first" else None
            moves = {
                Path(r["source"]).resolve(): Path(r["target"])
                for g in groups
                for r in g
                if r["operation_id"] != undone_op
            }
            full = playlist.path.read_bytes()
            _check_full(playlist, full, moves)
        assert not service.recovery_attention()["items"]
