"""0.9.10: a power cut before every durable step of an Undo of a restore.

The Undo runs once to count its steps: each database commit, each file that gets, loses or changes
its name, each copy, and each change in Plex. Then it runs once per step and stops there; nothing
after the cut happens. The next start recovers, and each time

* the song is whole in exactly one place, and the kept copy is whole;
* the kept copy never loses a rating, a play or a tag while the song is gone, and never gets one
  twice;
* the Undo can go on to the state from before the restore, or it is finished, or it refuses.
"""

from __future__ import annotations

import copy
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0910_restore_undo import (
    PREVIEW,
    _remove_all,
    _removed_ids,
    _restore,
    _state,
    _undo,
    pair,
    tagged,
)

from beatneat.application import exact_files, filesystem_safety
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService

__all__ = ["pair", "tagged"]  # fixtures shared with the Undo's own tests


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _refusal(name: str) -> Exception:
    """What a step raises when it does not work: a locked database, Plex, or the disk."""

    if name == "commit":
        return OperationalError("COMMIT", {}, Exception("database is locked"))
    if name.startswith("Plex"):
        return PlexIntegrationError("Plex did not answer.")
    return PermissionError("The file is open in another program.")


class _Steps:
    """Counts the durable steps. The power goes before step ``cut`` and does not come back; or
    (``fails``) only that one step does not work."""

    def __init__(self, library: _Library, patch: pytest.MonkeyPatch) -> None:
        self.names: list[str] = []
        self.cut: int | None = None
        self.fails = False
        self.on = False
        for module, name in (
            (os, "rename"),
            (os, "replace"),
            (os, "link"),
            (os, "unlink"),
            (os, "remove"),
            (exact_files, "_rename_handle"),
            (filesystem_safety, "remove_verified_file_by_handle"),
            (shutil, "copyfileobj"),
        ):
            patch.setattr(module, name, self._before(name, getattr(module, name)))
        plex = library.plex

        def request(method: str, url: str, *rest: Any) -> bytes:
            if method != "GET" or "/:/" in url:  # Plex counts and clears plays with GET
                self.step("Plex " + url.split("?")[0].rsplit("/", 1)[-1])
            return plex(method, url, *rest)

        _settings, client, _mapper = library.service._configured_plex()
        patch.setattr(client, "_transport", request)
        engine = library.service.session_factory.kw["bind"]
        event.listen(engine, "commit", self._commit)

    def _before(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def stepped(*args: Any, **options: Any) -> Any:
            self.step(name)
            return real(*args, **options)

        return stepped

    def _commit(self, _connection: Any) -> None:
        self.step("commit")

    def step(self, name: str) -> None:
        if not self.on:
            return
        if self.cut is not None and not self.fails and len(self.names) >= self.cut:
            raise SystemExit("synthetic power cut")
        self.names.append(name)
        if self.fails and self.cut == len(self.names) - 1:
            raise _refusal(name)

    def run(self, action: Callable[[], Any], cut: int | None) -> Any:
        self.names, self.cut, self.on = [], cut, True
        try:
            return action()
        finally:
            self.on = False


class _Saved:
    """The library, its recovery folder, its database and Plex, to start each round from."""

    def __init__(self, library: _Library, base: Path) -> None:
        self._library = library
        self._base = base
        self._copy = base / "saved"
        for name in ("Music", "backups"):
            shutil.copytree(base / name, self._copy / name)
        self._plex = self._plex_state()
        self._database(lambda live, saved: live.backup(saved))

    def _plex_state(self) -> dict[str, Any]:
        plex = self._library.plex
        return copy.deepcopy({"user": plex.user, "tracks": plex.tracks})

    def _database(self, work: Callable[[Any, Any], None]) -> None:
        engine = self._library.service.session_factory.kw["bind"]
        raw = engine.raw_connection()
        try:
            live = raw.driver_connection
            saved = type(live)(str(self._copy / "saved.db"))
            try:
                work(live, saved)
            finally:
                saved.close()
        finally:
            raw.close()

    def put_back(self) -> None:
        for name in ("Music", "backups"):
            shutil.rmtree(self._base / name)
            shutil.copytree(self._copy / name, self._base / name)
        for name, value in copy.deepcopy(self._plex).items():
            setattr(self._library.plex, name, value)
        self._database(lambda live, saved: saved.backup(live))


def _preview(service: AutomationService, run_id: str) -> dict[str, Any]:
    return dict(service.invoke(PREVIEW, {"restore_run_id": run_id, "synchronize_plex": False}))


# The reasons that may keep a song in the Library for good after a cut.
_HONEST = {"carry_unfinished", "belongs_together", "companion_in_use"}
# A removal cut between its intent and the proof of its staged playlists: the removal service keeps
# both for a person to look at, and nothing else may change those playlists.
_WAITS = "needs recovery from an earlier removal"


def _worth_a_cut(names: list[str], index: int) -> bool:
    """Of a row of plays, the first, the second and the last."""

    play = "Plex scrobble"
    return names[max(0, index - 2) : index + 2] != [play] * 4


def _names(cuts: list[str]) -> list[str]:
    return [where.split(": ", 1)[1] for where in cuts]


def _each_cut(
    library: _Library,
    steps: _Steps,
    saved: _Saved,
    run_id: str,
    check: Callable[[str], None],
    *,
    cuts: Callable[[int], range] = range,
) -> dict[str, list[str]]:
    """Run the Undo with a cut before each of its steps; what each cut ended in."""

    service = library.service

    def undo(cut: int | None) -> Any:
        confirmation = str(_preview(service, run_id)["confirmation_id"])
        return steps.run(
            lambda: service.execute_recovery_restore_undo(
                restore_run_id=run_id, confirmation_id=confirmation, synchronize_plex=False
            ),
            cut,
        )

    undo(None)
    names = list(steps.names)
    check("uncut")
    assert len(names) > 10
    ended: dict[str, list[str]] = {"goes on": [], "finished": [], "refused": [], "waits": []}
    for cut in cuts(len(names)):
        name = names[cut]
        if not _worth_a_cut(names, cut):
            continue
        saved.put_back()
        where = f"{cut}: {name}"
        if steps.fails:
            told = undo(cut)
            check(where)
            if told["status"] != "completed":
                assert told["failed"] or told["unfinished"] or told["remaining_count"], where
        else:
            with pytest.raises(SystemExit):
                undo(cut)
        recover_media_transactions(service.session_factory)
        check(where)
        after = _preview(service, run_id)
        codes = {str(item["code"]) for item in after["refused"]}
        if after["confirmation_id"]:
            try:
                result = _undo(service, run_id)
            except ValueError as reason:
                assert _WAITS in str(reason), where
                ended["waits"].append(where)
                check(where)
                continue
            assert result["status"] == "completed", (where, result["failed"], result["problems"])
            ended["goes on"].append(where)
            check("done")
        elif "already_undone" in codes:
            ended["finished"].append(where)
            check("done")
        else:
            assert codes <= _HONEST, (where, after["refused"])
            ended["refused"].append(where)
    return ended


@pytest.mark.parametrize("fails", [False, True], ids=["power_cut", "one_failure"])
def test_no_cut_or_failure_loses_or_doubles_anything(
    tagged: tuple[_Library, list[Path]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    """One song with a playlist line, tags, rating frames, Plex data and two companion files."""

    library, companions = tagged
    service = library.service
    song = library.removed.read_bytes()
    playlist = library.music / "Mix.m3u8"
    with_song = b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n"
    playlist.write_bytes(with_song)
    removed = library.remove()
    before, playlist_before = _state(library), playlist.read_bytes()
    assert (before["rating"], before["plays"]) == (8.0, 7)
    plan = service.preview_recovery_restore(run_ids=[str(removed["run_id"])])
    restored = service.execute_recovery_restore(
        run_ids=[str(removed["run_id"])],
        confirmation_id=str(plan["confirmation_id"]),
        synchronize_plex=plan["synchronize_plex"],
    )
    with_kept = library.kept.read_bytes()
    saved, steps = _Saved(library, tmp_path), _Steps(library, monkeypatch)
    steps.fails = fails

    def check(where: str) -> None:
        state = _state(library)
        assert state["plays"] <= 7, where
        assert state["kept"] in {with_kept, before["kept"]}, where
        if where in {"uncut", "done"}:
            assert state == before and playlist.read_bytes() == playlist_before
        elif state["removed"] is None:
            assert state == before, where
        else:
            assert state["removed"] == song and playlist.read_bytes() == with_song, where
        if where == "uncut":
            assert not any(path.exists() for path in companions)

    ended = _each_cut(library, steps, saved, str(restored["restore_run_id"]), check)

    # Only a cut while Plex takes the rating, plays and tags leaves an open question.
    assert ended["refused"] and ended["goes on"] and ended["finished"], ended
    first, last = (int(ended["refused"][index].split(":")[0]) for index in (0, -1))
    assert {name.split()[0] for name in _names(ended["refused"])} <= {"Plex", "commit"}
    # Each tag edit now has two durable receipts: intent before the request
    # and a verified read afterwards. Neither is a second Plex mutation.
    refused = _names(ended["refused"])
    assert refused.count("Plex all") <= 3 and refused.count("Plex scrobble") <= 7
    assert refused.count("Plex rate") <= 1 and refused.count("commit") <= 2 * 3 + 1
    assert last - first <= 1 + 7 + 3 * 3 and len(ended["waits"]) <= 1, ended


@pytest.mark.parametrize("put_back", [False, True], ids=["move", "put-back"])
def test_no_cut_while_a_song_is_put_back_loses_anything(
    pair: tuple[_Library, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, put_back: bool
) -> None:
    """Two songs share a carry and the second can't leave: the first is put back, then what the
    kept copy got is taken away again."""

    library, second = pair
    service = library.service
    playlist = library.music / "Mix.m3u8"
    lines = b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\nDevice Copies/iPod-2/High Hopes.mp3"
    playlist.write_bytes(lines + b"\r\n")
    songs = {path: path.read_bytes() for path in (library.removed, second)}
    operations = _removed_ids(_remove_all(library, [library.kept, library.removed, second]))
    before = _state(library)
    restored = _restore(service, operations)
    run_id = str(restored["restore_run_id"])
    after = _state(library)
    stuck = Path(str(_preview(service, run_id)["undoable"][1]["path"]))
    saved, steps = _Saved(library, tmp_path), _Steps(library, monkeypatch)
    real = service._delete_library_file
    boundary = None

    def refuse(source: Path, **options: Any) -> bool:
        nonlocal boundary
        if source == stuck and steps.on:
            if steps.cut is None:
                boundary = len(steps.names)
            options["failed"].append(
                {"path": str(source), "message": "It is in use.", "operation_id": "0" * 32}
            )
            return True
        return bool(real(source, **options))

    monkeypatch.setattr(service, "_delete_library_file", refuse)

    def check(where: str) -> None:
        state = _state(library)
        there = [path for path in songs if path.exists()]
        assert all(path.read_bytes() == songs[path] for path in there), where
        assert state["plays"] <= 10, where
        if where == "uncut":
            assert state == after and len(there) == 2
        elif where == "done":
            assert state == before and not there
        elif len(there) < 2:
            assert (state["rating"], state["plays"]) == (8.0, 10), where

    def phase(count: int) -> range:
        # Both cases start with a complete run. Split its durable steps at the
        # second song's refusal, before the first song has to be put back.
        assert boundary is not None and 0 < boundary < count
        return range(boundary, count) if put_back else range(boundary)

    ended = _each_cut(library, steps, saved, run_id, check, cuts=phase)

    assert ended["refused"] and ended["goes on"] and not ended["finished"], ended
    assert {name.split()[0] for name in _names(ended["refused"])} <= {"Plex", "commit"}
    # At most one unresolved removal per phase, two in total.
    assert len(ended["waits"]) <= 1, ended
