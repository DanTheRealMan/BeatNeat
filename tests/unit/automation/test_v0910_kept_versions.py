"""0.9.10: another program saved a playlist, and then an Undo puts its own lines there. The answer
says so. The playlist as that program saved it is kept, and Activity brings it back."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0910_restored_lines import (
    CHANGES,
    _changed,
    convert,
    lossless,
    remove,
    rename,
    songs,  # noqa: F401 (the fixture)
)

from beatneat.application import playlist_file_transactions, playlist_versions
from beatneat.application.playlist_catch_up import RECEIPT_NAME
from beatneat.application.transaction_recovery import recover_media_transactions

THEIRS = b"# theirs\n"


def _saves(playlist: Path, more: bytes = THEIRS) -> bytes:
    """Another program saves the playlist with a line of its own."""

    data = playlist.read_bytes() + more
    playlist.write_bytes(data)
    return data


def _rows(library: Any) -> list[dict[str, Any]]:
    every = library.service.invoke("history.activity", {"limit": 50})["entries"]
    return [each for each in every if "as it was before an Undo" in each["title"]]


def _codes(answers: list[Any]) -> list[tuple[str, str]]:
    return [
        (Path(left["path"]).name, left["code"])
        for each in answers
        for left in (each or {}).get("playlists_left", ())
    ]


def _undone(library: Any, kind: str, song: Path, between: Any = None) -> list[Any]:
    """The change, what happens ``between``, and its Undo: every answer of that."""

    service, answers = library.service, []
    if kind == "remove":
        removed = library.remove(song)
        between()
        return list(library.restore(removed)["restored"])
    invoke = service.invoke

    def listen(name: str, *args: Any, **kwargs: Any) -> Any:
        answers.append(invoke(name, *args, **kwargs))
        return answers[-1]

    undo = CHANGES[kind](library, song)
    between()
    service.invoke = listen
    try:
        answers.append(undo())
    finally:
        del service.invoke
    return answers


@pytest.mark.parametrize("kind", CHANGES)
def test_what_another_program_saved_is_kept_and_comes_back(songs: Any, kind: str) -> None:  # noqa: F811
    evening, night = songs.lists
    before = songs.files()
    theirs: list[bytes] = []
    answers = _undone(songs, kind, _changed(songs, kind), lambda: theirs.append(_saves(evening)))

    assert _codes(answers) == [(evening.name, "playlist_own_lines")]
    (left,) = [each for one in answers for each in (one or {}).get("playlists_left", ())]
    assert "Another program saved this playlist" in left["message"]
    assert evening.read_bytes() == before[evening.name] + THEIRS
    assert night.read_bytes() == before[night.name]
    (row,) = _rows(songs)
    assert row["title"] == f'Kept the playlist "{evening.name}" as it was before an Undo'
    assert row["undo_operation"] == "library.playlists.catch_up.undo"

    done = songs.service.invoke(row["undo_operation"], {"operation_id": row["undo_operation_id"]})
    assert done["restored"] == [str(evening)] and "before the Undo" in done["message"]
    assert evening.read_bytes() == theirs[0]
    assert night.read_bytes() == before[night.name]
    after = {row["title"]: row for row in _rows(songs)}
    assert len(after) == 2 and all(not each.get("undo_operation") for each in after.values())
    assert not [name for name in songs.files() if name.endswith(".part")]


@pytest.mark.parametrize("kind", CHANGES)
def test_only_changes_of_beatneat_need_no_such_version(songs: Any, kind: str) -> None:  # noqa: F811
    other = _changed(songs, kind)
    answers = _undone(songs, kind, other, lambda: remove(songs, songs.songs[0]))
    assert _codes(answers) == [] and _rows(songs) == []


def test_undos_that_follow_each_other_share_one_version(songs: Any) -> None:  # noqa: F811
    evening = songs.lists[0]
    undos = [rename(songs, songs.songs[number]) for number in (1, 2, 3)]
    theirs = _saves(evening)
    for undo in (undos[1], undos[0], undos[2]):
        assert _codes([undo()]) == [(evening.name, "playlist_own_lines")]
    (row,) = _rows(songs)
    songs.service.invoke(row["undo_operation"], {"operation_id": row["undo_operation_id"]})
    assert evening.read_bytes() == theirs


def test_the_other_program_saves_it_again_in_between(songs: Any) -> None:  # noqa: F811
    evening = songs.lists[0]
    undos = [rename(songs, songs.songs[number]) for number in (1, 2)]
    _saves(evening)
    undos[1]()
    second = _saves(evening, b"# theirs, too\n")
    undos[0]()
    rows = _rows(songs)
    assert len(rows) == 2
    # The older one is not what the playlist holds now: it says so and changes nothing.
    newer, older = rows
    with pytest.raises(ValueError, match="changed since that Undo"):
        songs.service.invoke(older["undo_operation"], {"operation_id": older["undo_operation_id"]})
    songs.service.invoke(newer["undo_operation"], {"operation_id": newer["undo_operation_id"]})
    assert evening.read_bytes() == second


@pytest.mark.parametrize("kind", CHANGES)
def test_without_the_copy_the_playlist_stays(
    songs: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    evening, night = songs.lists
    whole = night.read_bytes()
    other = _changed(songs, kind)

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    theirs: list[bytes] = []

    def between() -> None:
        theirs.append(_saves(evening))
        monkeypatch.setattr(playlist_versions, "_begin", full)

    if kind == "remove":  # it would have no second Undo, so the song waits in recovery
        removed = songs.remove(other)
        between()
        answer = songs.restore(removed)
        (failed,) = answer["failed"]
        assert answer["restored"] == [] and "The drive is full" in failed["message"], answer
        assert not other.exists() and evening.read_bytes() == theirs[0]
        monkeypatch.undo()
        # A failed restore is taken in again only when somebody asks for it.
        again = {"run_ids": [removed["run_id"]], "retry_refused": True}
        plan = songs.service.invoke("library.recovery.restore.preview", again)
        again["confirmation_id"] = plan["confirmation_id"]
        (row,) = songs.service.invoke("library.recovery.restore.execute", again)["restored"]
        assert _codes([row]) == [(evening.name, "playlist_own_lines")]
        assert evening.read_bytes() == whole + THEIRS and night.read_bytes() == whole
        return
    assert _codes(_undone(songs, kind, other, between)) == [(evening.name, "playlist_changed")]
    assert other.is_file() and night.read_bytes() == whole
    assert evening.read_bytes() == theirs[0] and _rows(songs) == []


@pytest.mark.parametrize("cut", ["kept", "changed", "settled"])
@pytest.mark.parametrize("kind", ["rename", "convert", "lossless"])
def test_a_program_that_ends_in_the_middle(
    songs: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    cut: str,
) -> None:
    evening = songs.lists[0]
    whole = evening.read_bytes()

    class Ended(BaseException):
        pass

    def end(*_args: Any, **_kwargs: Any) -> None:
        raise Ended

    undo = {"rename": rename, "convert": convert, "lossless": lossless}[kind](
        songs, _changed(songs, kind)
    )
    theirs = _saves(evening)
    module: Any = playlist_file_transactions
    step = {"kept": "publish_playlist_swap", "changed": "settle_version", "settled": "_is_held"}
    align = module.align_playlist_swap
    with monkeypatch.context() as patch:
        patch.setattr(module, step[cut], end)
        if cut == "kept":
            patch.setattr(module, "align_playlist_swap", end)
        with pytest.raises(Ended):
            undo()
    assert module.align_playlist_swap is align
    for _start in range(2):
        recover_media_transactions(songs.service.session_factory)
    rows = _rows(songs)
    if evening.read_bytes() == theirs:  # taken back: nothing changed, so nothing is offered
        assert rows == []
        undo()
        rows = _rows(songs)
    assert evening.read_bytes() == whole + THEIRS
    (row,) = rows
    songs.service.invoke(row["undo_operation"], {"operation_id": row["undo_operation_id"]})
    assert evening.read_bytes() == theirs


def test_a_receipt_that_is_gone_offers_nothing(songs: Any) -> None:  # noqa: F811
    evening = songs.lists[0]
    undo = rename(songs, songs.songs[1])
    _saves(evening)
    undo()
    (receipt,) = songs.music.parent.rglob(f"playlist-catch-up/*/{RECEIPT_NAME}")
    receipt.unlink()
    every = songs.service.invoke("history.activity", {"limit": 50})["entries"]
    (row,) = [each for each in every if each["title"] == "Playlists before an Undo"]
    assert not row.get("undo_operation")
