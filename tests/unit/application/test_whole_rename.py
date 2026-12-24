"""One frozen inventory and one complete child plan per album."""

from pathlib import Path

import pytest
from sqlalchemy import update
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.application import playlist_file_updates, whole_rename
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.db.models import InventoryRecordModel

PATTERN = "{album_artist}/{album}/{title}.mp3"


def _recheck(
    library: NamedLibrary, album: whole_rename.LibraryAlbum, template: str = PATTERN
) -> None:
    preview = whole_rename.recheck_album(
        library.service.session_factory, album.paths, naming_template=template, digest=album.digest
    )
    assert album.preview and preview.plan == album.preview.plan


def test_group_across_folders_and_discs_only_inside_each_saved_root(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        others = tmp_path / "Other"
        others.mkdir()
        library.service.add_root(others)
        other = NamedLibrary(library.service, others).song("old.mp3", title="Third", year="1964")
        a = library.song("Rip/a.mp3", title="First", disc="1/2", year="1966")
        b = library.song("Rip2/b.mp3", title="Second", disc="2/2", year="1966")
        gone = library.song("Rip/c.mp3", title="Gone", album="Missing")
        gone.unlink()
        right = library.song(
            "The Alders/Fair (1971)/01 - Calm.mp3", title="Calm", album="Fair", year="1971"
        )
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=YEAR_PATTERN
        )
        by_path = {path: album for album in albums for path in album.paths}
        assert len(albums) == 4
        assert set(by_path[a].paths) == {a, b}
        assert by_path[other].paths == (other,)
        assert by_path[right].status == "unchanged"
        assert by_path[gone].status == "unavailable"
        _recheck(library, by_path[a], YEAR_PATTERN)
        assert a.is_file() and b.is_file()


def test_one_unmovable_song_holds_its_album_but_not_the_next(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a, b = library.album("Rip", 2)
        target = library.root / "The Alders/Coastlines/Song 1.mp3"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"occupied")
        independent = library.song("Elsewhere/c.mp3", title="Calm", album="Fair")
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        by_path = {path: album for album in albums for path in album.paths}
        assert by_path[a].status == "held" and by_path[a].reason
        assert {song.status for song in by_path[b].songs} == {"held"}
        assert by_path[independent].status == "move"
        _recheck(library, by_path[independent])


def test_cross_album_collision_and_blocked_cover_hold_both_claimants(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("The Alders/Piers/one.mp3", title="A")
        b = library.song("Incoming/two.mp3", title="B", album="Piers")
        a.with_name("cover.jpg").write_bytes(b"cover")
        destination = library.root / "The Alders/Coastlines"
        destination.mkdir(parents=True)
        (destination / "cover.jpg").write_bytes(b"different")
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        assert len(albums) == 2 and all(
            album.status == "held" and "cover" in album.reason for album in albums
        )
        assert a.is_file() and b.is_file()
        template = "{title}.mp3"
        library.song("Incoming/third.mp3", title="B", album="Fair")
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=template
        )
        held = [album for album in albums if album.status == "held"]
        assert len(held) == 2 and all("destination" in album.reason for album in held)


def test_one_playlist_search_binds_edits_and_detects_late_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(
        tmp_path, naming_template=PATTERN, playlist_files_follow_changes=True
    ) as library:
        a = library.song("Rip/a.mp3", title="First")
        library.song("Next/b.mp3", title="Second", album="Other")
        playlist = library.root / "Morning.m3u"
        playlist.write_bytes(b"Rip/a.mp3\n")
        called: list[int] = []
        actual = playlist_file_updates.plan_playlist_review

        def count(*args, **kwargs):
            called.append(1)
            return actual(*args, **kwargs)

        monkeypatch.setattr(playlist_file_updates, "plan_playlist_review", count)
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        assert len(called) == 1
        album = next(item for item in albums if a in item.paths)
        assert album.preview and album.preview.plan.playlist_edits[0].path == playlist
        _recheck(library, album)
        playlist.write_bytes(b"# altered\nRip/a.mp3\n")
        with pytest.raises(FilenameRenameError):
            _recheck(library, album)


def test_closed_scope_rechecks_even_unchanged_votes_and_source_bytes(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        song = library.song("Rip/a.mp3", title="First")
        right = library.song("The Alders/Coastlines/Second.mp3", title="Second")
        factory = library.service.session_factory
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        assert {(s.source, s.status) for s in album.songs} == {(song, "move"), (right, "unchanged")}
        _recheck(library, album)
        with factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(right))
                .values(year=1975)
            )
        with pytest.raises(FilenameRenameError):
            _recheck(library, album)
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        song.write_bytes(b"changed")
        with pytest.raises(FilenameRenameError):
            _recheck(library, album)


def test_inventory_changes_during_preview_invalidate_the_whole_plan(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        library.song("Rip/a.mp3", title="First")
        fired = False

        def changed(done: int, total: int, message: str) -> None:
            nonlocal fired
            if not fired:
                fired = True
                library.song("Elsewhere/b.mp3", title="Second")

        with pytest.raises(FilenameRenameError):
            whole_rename.preview_library(
                library.service.session_factory, naming_template=PATTERN, progress=changed
            )


def test_album_title_index_is_read_once_for_many_albums(tmp_path: Path) -> None:
    from sqlalchemy import event

    with named_library(tmp_path) as library:
        library.song("Rip/a.mp3", title="First", album="Wind", year="1971")
        library.song("Other/b.mp3", title="Second", album="Rain", year="1972")
        factory = library.service.session_factory
        with factory() as session:
            engine = session.get_bind()
        reads: list[str] = []

        def observed(conn, cursor, statement, params, ctx, many):
            if "SELECT DISTINCT coalesce(album, '')" in statement:
                reads.append(statement)

        event.listen(engine, "before_cursor_execute", observed)
        try:
            albums = whole_rename.preview_library(factory, naming_template=YEAR_PATTERN)
        finally:
            event.remove(engine, "before_cursor_execute", observed)
        assert [album.status for album in albums] == ["move", "move"]
        assert len(reads) == 1


def test_new_sibling_requires_fresh_preview_even_under_an_older_pattern(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        library.song("Rip/a.mp3", title="First")
        (album,) = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        library.song("Other/b.mp3", title="Second", album="COASTLINES")
        with pytest.raises(FilenameRenameError):
            _recheck(library, album)


def test_two_albums_claiming_one_image_role_across_formats_both_wait(tmp_path: Path) -> None:
    template = "{album}/{title}.mp3"
    with named_library(tmp_path, naming_template=template) as library:
        a = library.song("First/a.mp3", title="Wind", album_artist="Band A")
        b = library.song("Second/b.mp3", title="Rain", album_artist="Band B")
        a.with_name("cover.png").write_bytes(b"First")
        b.with_name("Cover.jpg").write_bytes(b"Second")
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=template
        )
        assert len(albums) == 2
        assert all(album.status == "held" and "cover" in album.reason for album in albums)


def test_recheck_includes_unchanged_siblings_that_voted_for_the_album(tmp_path: Path) -> None:
    import os

    with named_library(tmp_path, naming_template=PATTERN) as library:
        library.song("Rip/a.mp3", title="First")
        right = library.song("The Alders/Coastlines/Second.mp3", title="Second")
        (album,) = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        stat = right.stat()
        right.write_bytes(right.read_bytes()[:-1] + b"!")
        os.utime(right, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with pytest.raises(FilenameRenameError):
            _recheck(library, album)


def test_wait_for_the_departing_cover_then_rebuild_the_arriving_plan(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        arriving = library.song("Incoming/a.mp3", title="First", album="Piers")
        departing = library.song("The Alders/Piers/old.mp3", title="Second")
        departing.with_name("cover.jpg").write_bytes(b"cover")
        first, second = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        assert first.paths == (departing,) and second.paths == (arriving,)
        assert second.requires == (departing,)
        assert first.preview
        full = whole_rename.recheck_album(
            library.service.session_factory,
            first.paths,
            naming_template=PATTERN,
            digest=first.digest,
            expected_plan_id=first.preview.plan.plan_id,
            for_copy=True,
        )
        result = library.service.execute_filename_rename(
            list(first.paths), confirmation_id=full.plan.plan_id
        )
        try:
            _recheck(library, second)
        finally:
            library.service.undo_filename_rename(result["operation_id"])


def test_a_shared_playlist_gives_each_album_only_its_own_lines(tmp_path: Path) -> None:
    """0.9.8: a playlist that names several albums no longer holds them."""
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("Rip/a.mp3", title="First")
        b = library.song("Next/b.mp3", title="Second", album="Other")
        last = library.song("Last/c.mp3", title="Third", album="Calm")
        playlist = library.root / "Morning.m3u"
        playlist.write_bytes(b"#EXTM3U\r\nRip/a.mp3\r\nNext/b.mp3\r\n")
        factory = library.service.session_factory
        albums = whole_rename.preview_library(factory, naming_template=PATTERN)
        assert {album.status for album in albums} == {"move"}
        by_path = {path: album for album in albums for path in album.paths}
        assert by_path[last].preview and not by_path[last].preview.plan.playlist_edits
        for path, line in ((a, 2), (b, 3)):
            album = by_path[path]
            assert album.preview and album.digest
            (edit,) = album.preview.plan.playlist_edits
            assert edit.shared and edit.path == playlist
            assert [entry.line for entry in edit.entries] == [line]
            (shared,) = album.shared_playlists
            assert shared.entries == edit.entries
            assert shared.size == playlist.stat().st_size
            assert edit.shared_base == (shared.size, shared.sha256)
            assert album.reviewed_id != album.preview.plan.plan_id
            document = edit.document()
            assert playlist_file_updates.PlaylistEdit.from_document(document) == edit
            for bad in (True, {"size": shared.size}, {"size": -1, "sha256": shared.sha256}):
                with pytest.raises(ValueError):
                    playlist_file_updates.PlaylistEdit.from_document({**document, "shared": bad})


def test_a_shared_playlist_rechecks_against_the_albums_before_it(tmp_path: Path) -> None:
    from beatneat.application.filename_rename import FilenameRenameService

    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("Rip/a.mp3", title="First")
        b = library.song("Next/b.mp3", title="Second", album="Other")
        playlist = library.root / "Morning.m3u"
        playlist.write_bytes(b"#EXTM3U\r\nRip/a.mp3\r\nNext/b.mp3\r\n")
        factory = library.service.session_factory
        albums = whole_rename.preview_library(factory, naming_template=PATTERN)
        first, second = (next(x for x in albums if path in x.paths) for path in (a, b))

        def recheck(album, earlier=None, *, for_copy=False):
            return whole_rename.recheck_album(
                factory,
                album.paths,
                naming_template=PATTERN,
                digest=album.digest,
                expected_plan_id=album.reviewed_id,
                for_copy=for_copy,
                shared_playlists=album.shared_playlists,
                earlier=earlier,
            )

        full = recheck(first, for_copy=True)
        service = FilenameRenameService(factory)
        receipt = service.execute(full.plan, confirmation_id=full.plan.plan_id)
        renamed = playlist.read_bytes()
        assert renamed == b"#EXTM3U\r\nThe Alders/Coastlines/First.mp3\r\nNext/b.mp3\r\n"
        # The second album sees the first one's new line only when told it may be there.
        with pytest.raises(FilenameRenameError, match=r"Morning\.m3u"):
            recheck(second)
        earlier = {playlist: first.shared_playlists[0].entries}
        (edit,) = recheck(second, earlier).plan.playlist_edits
        assert edit.shared and edit.original.identity.size_bytes == len(renamed)
        assert [(entry.line, entry.before) for entry in edit.entries] == [(3, "Next/b.mp3")]
        # Any other change in the playlist needs a new preview.
        playlist.write_bytes(renamed + b"Last/c.mp3\r\n")
        with pytest.raises(FilenameRenameError, match=r"Morning\.m3u"):
            recheck(second, earlier)
        playlist.write_bytes(renamed)
        service.undo(receipt.operation_id)
        assert playlist.read_bytes() == b"#EXTM3U\r\nRip/a.mp3\r\nNext/b.mp3\r\n"
        assert recheck(second, earlier).plan.playlist_edits[0].shared


def test_only_moving_approved_songs_reopen_review(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        moving = library.song("Rip/a.mp3", title="First")
        right = library.song("The Alders/Coastlines/Second.mp3", title="Second")
        other = library.song("Rip/b.mp3", title="Third")
        held = library.song("Other/c.mp3", title="Fourth", album="Wind")
        conflict = library.root / "The Alders/Wind/Fourth.mp3"
        conflict.parent.mkdir(parents=True, exist_ok=True)
        conflict.write_bytes(b"occupied")
        for song in (moving, right, held):
            library.approve(song, date="1971")
        albums = whole_rename.preview_library(
            library.service.session_factory, naming_template=PATTERN
        )
        assert {song.source: song.reopens_approval for album in albums for song in album.songs} == {
            moving: True,
            right: False,
            other: False,
            held: False,
        }


def test_whole_preview_and_move_recheck_never_hash_a_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import metadata_mutation
    from beatneat.application.filename_rename import FilenameRenameService

    with named_library(tmp_path, naming_template=PATTERN) as library:
        library.song("Rip/a.mp3", title="First")
        library.song("The Alders/Coastlines/Second.mp3", title="Second")
        factory = library.service.session_factory

        def forbidden(*args, **kwargs):
            pytest.fail("A whole-library preview or move preflight hashed an audio file.")

        monkeypatch.setattr(metadata_mutation, "_capture_identity", forbidden)
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        assert album.preview and album.status == "move"
        assert album.preview.plan.members[0].source.sha256_hex == ""
        _recheck(library, album)
        FilenameRenameService(factory)._preflight_current(album.preview.plan)


def test_quick_plan_is_never_executable_until_full_copy_recheck(tmp_path: Path) -> None:
    from hashlib import sha256

    from beatneat.application.filename_rename import FilenameRenameService

    with named_library(tmp_path, naming_template=PATTERN) as library:
        source = library.song("Rip/a.mp3", title="First")
        factory = library.service.session_factory
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        assert album.preview
        quick = album.preview.plan
        renamer = FilenameRenameService(factory)
        with pytest.raises(FilenameRenameError):
            renamer.execute(quick, confirmation_id=quick.plan_id)
        assert source.is_file()
        with pytest.raises(FilenameRenameError):
            whole_rename.recheck_album(
                factory,
                album.paths,
                naming_template=PATTERN,
                digest=album.digest,
                for_copy=True,
                expected_plan_id="0" * 64,
            )
        plan = whole_rename.recheck_album(
            factory,
            album.paths,
            naming_template=PATTERN,
            digest=album.digest,
            for_copy=True,
            expected_plan_id=quick.plan_id,
        ).plan
        assert plan.plan_id != quick.plan_id
        assert plan.members[0].source.sha256_hex == sha256(source.read_bytes()).hexdigest()
        receipt = renamer.execute(plan, confirmation_id=plan.plan_id)
        assert plan.members[0].target_path.exists() and not source.exists()
        renamer.undo(receipt.operation_id)
        assert source.exists()


def test_copies_refuse_a_replacement_during_the_first_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from beatneat.application import metadata_mutation

    with named_library(tmp_path, naming_template=PATTERN) as library:
        source = library.song("Rip/a.mp3", title="First")
        factory = library.service.session_factory
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        replacement = source.with_suffix(".new")
        replacement.write_bytes(source.read_bytes())
        stat = source.stat()
        os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        original = metadata_mutation._capture_identity
        seen = []

        def exchange(path, cls):
            result = original(path, cls)
            seen.append(path)
            replacement.replace(path)
            return result

        monkeypatch.setattr(metadata_mutation, "_capture_identity", exchange)
        with pytest.raises(FilenameRenameError):
            whole_rename.recheck_album(
                factory, album.paths, naming_template=PATTERN, digest=album.digest, for_copy=True
            )
        assert seen == [source]


def test_copy_route_with_only_time_and_size_still_hashes_at_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from beatneat.application import filename_rename

    with named_library(tmp_path, naming_template=PATTERN) as library:
        library.song("Rip/a.mp3", title="First")
        factory = library.service.session_factory
        actual = filename_rename.quick_source

        def no_id(path):
            return replace(actual(path), file_id=0, changed=None)

        monkeypatch.setattr(filename_rename, "quick_source", no_id)
        (album,) = whole_rename.preview_library(factory, naming_template=PATTERN)
        assert album.preview and album.status == "move"
        plan = whole_rename.recheck_album(
            factory, album.paths, naming_template=PATTERN, digest=album.digest, for_copy=True
        ).plan
        assert len(plan.members[0].source.sha256_hex) == 64


def test_256_quick_sources_fit_the_same_compact_journal_as_verified_copies(tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.application.filename_rename import (
        FilenameRenameMember,
        FilenameRenamePlan,
        QuickSource,
        _require_journal_room,
    )
    from beatneat.application.mutation_plan import SourceIdentity

    root = tmp_path / "Music"
    old = root / ("Incoming" * 8)
    new = root / ("Coastlines" * 8)
    verified = tuple(
        FilenameRenameMember(
            SourceIdentity(old / f"{n}.mp3", 1000, 100, "a" * 64),
            new / f"Song {n}.mp3",
            root,
        )
        for n in range(256)
    )
    copies = FilenameRenamePlan("b" * 64, PATTERN, False, tmp_path / "Backups", verified)
    _require_journal_room(copies)
    quick = replace(
        copies,
        members=tuple(
            replace(item, source=QuickSource(item.source.path, 1000, 100, "", 1, n, 42, 1))
            for n, item in enumerate(verified, 1)
        ),
    )
    _require_journal_room(quick)
    assert all(
        isinstance(item.source, QuickSource) and not item.source.sha256_hex
        for item in quick.members
    )
