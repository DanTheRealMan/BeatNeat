"""Undo against histories of physical entries, including identical song names."""

from collections.abc import Callable, Iterator
from datetime import datetime
from functools import cache
from itertools import combinations, product
from pathlib import Path
from unittest.mock import patch

import pytest

from beatneat.application import playlist_file_transactions as transactions
from beatneat.application import removal_playlist_undo as undo
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.playlist_catch_up import CatchUpStep
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.domain.playlist_files import _records, _songs_of, playlist_path_key, rewrite_playlist

# A person's entry has a fresh ID, even if the exact same recording is already there.
# Keep IDs in the editor, never in the bytes passed to BeatNeat.
type Entry = tuple[int, bytes]
type ListImage = tuple[Entry, ...]
SONGS = (b"a.mp3\n", b"b.mp3\n", b"x.mp3\n")


def _edits(rows: ListImage, serial: int) -> Iterator[ListImage]:
    n = len(rows)
    for i in range(n + 1):
        for song in SONGS:
            for line in (song, b"./" + song, b"#EXTINF:1,Mine\n" + song):
                yield (*rows[:i], (serial, line), *rows[i:])
            if i < n:
                yield (*rows[:i], (serial, song), *rows[i + 1 :])
        if i < n:
            key, text = rows[i]
            yield rows[:i] + rows[i + 1 :]
            yield (*rows[:i], (key, b"./" + text), *rows[i + 1 :])
    for i, j in combinations(range(n), 2):
        yield (*rows[:i], rows[j], *rows[i + 1 : j], rows[i], *rows[j + 1 :])
    for i, j in combinations(range(n + 1), 2):
        block = rows[i:j]
        rest = rows[:i] + rows[j:]
        for k in range(len(rest) + 1):
            if k != i:
                yield rest[:k] + block + rest[k:]
        copy = tuple((serial + offset, text) for offset, (_, text) in enumerate(block))
        for k in range(n + 1):
            yield rows[:k] + copy + rows[k:]


def _histories(rows: ListImage) -> Iterator[ListImage]:
    yield rows
    for once in _edits(rows, 10):
        yield once
        yield from _edits(once, 20)


def removal(
    playlist: Path, saved: bytes, source: Path, kept: Path, repairs: tuple[CatchUpStep, ...] = ()
) -> Callable[[bytes], tuple[bytes, bool]]:
    """One recorded substitution. Only the journal, backup and disk are fakes."""
    delta = rewrite_playlist(playlist, saved, {source: kept})
    assert delta
    size, digest = undo._identity(saved)
    snapshot = NfoFileSnapshot(PathIdentity(playlist, size, 1, digest), 1, 1)
    edit = undo.PlaylistEdit(playlist.parent, snapshot, *undo._identity(delta.data), delta.entries)
    successor = {"path": str(kept)}
    own = undo._Change("remove", False, edit, source, successor, playlist.parent)
    details = {
        "playlist_edits": [edit.document()],
        "playlist_successor": successor,
        "recovery_path": str(playlist.parent / "backup"),
    }

    @cache
    def restore(now: bytes) -> tuple[bytes, bool]:
        # Only identical bytes share an execution. Each history checks its own personal entries.
        planner = undo.RemovalPlaylistUndo(None, simulate=True)
        planner._now = {playlist: now}
        planner._journal = {playlist: [own]}
        planner._others = {}
        with (
            patch.object(undo, "_saved", lambda change: saved),
            patch.object(undo, "_playlists_from_document", lambda value: (edit,)),
            patch.object(undo, "catch_up_steps", lambda *_: list(repairs)),
        ):
            planned = planner.plan("remove", source, details)
        if planned.edits:
            assert not planned.left and len(planned.edits) == 1
            return planner._now[playlist], True
        (left,) = planned.left_documents()
        assert left["path"] == str(playlist) and "playlist editor" in left["message"]
        assert not planned.rebuilt
        return planner._now[playlist], False

    return restore


def test_every_single_and_pair_of_edits_then_undo_twice(tmp_path: Path) -> None:
    playlist = tmp_path / "Mix.m3u8"
    histories = identical = 0
    for n in range(5):
        for original in product(SONGS, repeat=n):
            if SONGS[0] not in original:
                continue  # No substitution, hence no Undo for this playlist.
            saved = b"".join(original)
            restore = removal(playlist, saved, tmp_path / "a.mp3", tmp_path / "b.mp3")
            rows = tuple((i, SONGS[1] if s == SONGS[0] else s) for i, s in enumerate(original))
            written = b"".join(line for _, line in rows)
            for current in _histories(rows):
                histories += 1
                now = b"".join(line for _, line in current)
                actual, changed = restore(now)
                assert restore(actual) == (actual, False)
                if now == written:
                    # A byte-identical re-save is indistinguishable from the recorded file.
                    identical += current != rows
                    assert changed and actual == saved
                    continue
                assert not changed and actual == now, (original, current)
                for i, (identity, text) in enumerate(current):
                    if identity >= 10:
                        start = sum(len(s) for _, s in current[:i])
                        assert actual[start : start + len(text)] == text
    assert histories == 2_417_818 and identical > 0


@pytest.mark.parametrize("gap", [True, False])
def test_only_an_unbroken_chain_can_return_the_middle_copy(tmp_path: Path, gap: bool) -> None:
    playlist = tmp_path / "List.m3u"
    source, kept = tmp_path / "a.mp3", tmp_path / "b.mp3"
    saved = b"b.mp3\r\n./a.mp3\nx.mp3\nb.mp3\n"
    written = saved.replace(b"./a", b"./b")
    middle = written.replace(b"x.mp3", b"y.mp3")
    outside = b"# Outside\n" + middle if gap else middle
    current = outside.replace(b"y.mp3", b"z.mp3")
    steps = (
        CatchUpStep(datetime(2025, 1, 1), undo._identity(written), undo._identity(middle)),
        CatchUpStep(datetime(2025, 1, 2), undo._identity(outside), undo._identity(current)),
    )
    expected = current if gap else saved.replace(b"x.mp3", b"z.mp3")
    assert removal(playlist, saved, source, kept, steps)(current) == (expected, not gap)

    playlist.write_bytes(saved)
    original, _ = transactions.read_sidecar_file(playlist, maximum_bytes=len(saved))
    delta = rewrite_playlist(playlist, saved, {source: kept})
    assert delta and delta.data == written
    edit = undo.PlaylistEdit(tmp_path, original, *undo._identity(written), delta.entries)
    playlist.write_bytes(current)

    def journal(*, keep):
        keep(None, datetime.min)
        return ()

    with (
        patch("beatneat.db.newer_playlist_changes.playlist_steps", return_value={}),
        patch.object(undo, "removal_steps", return_value={}),
        patch("beatneat.application.playlist_catch_up.catch_up_steps", return_value=steps),
    ):
        proposal = transactions.undo_own_lines(edit, (kept, source), journal, saved)
        assert proposal and proposal[1:] == (current, expected)
    assert playlist.read_bytes() == current


def test_every_rendering_normalizes_to_the_same_song_keys() -> None:
    playlist = Path(__file__).parent / "Mix.m3u8"
    forms = [
        (playlist_path_key(playlist.with_name(name)), prefix + line + "\n")
        for letter in "ABX"
        for name in [letter + ".mp3"]
        for line in [name, str(playlist.with_name(name))]
        for prefix in ["", f"#EXTINF:1,{letter}\n"]
    ]
    for n in range(6):
        for rendered in product(forms, repeat=n):
            data = "".join(text for _, text in rendered).encode()
            records = _records(playlist, data)[2]
            actual = _songs_of(playlist, records, None)
            assert [song.key for song in actual] == [key for key, _ in rendered]
